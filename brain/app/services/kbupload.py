"""An upload on /kb: any number of files, folders or ZIPs (ADR 0047), in this order:

1. `receive`: the files are only stored.
2. `check` (worker): archives are opened and every file is read, cleaned and cut on trial. Whatever could need a person is
   found here: text that can't be read, lists of people, a name that is already taken. So is the work ahead (passages).
3. A person decides (`decide`): questions must be answered, suggestions may be followed or not. Nothing is picked for them.
4. `start` -> `add` (worker): the chosen files become documents and are indexed. From here nothing stops to ask.
5. Review (`review`): what to look at afterwards; with `review_first` nothing is used for answers before `put_live`.

Every file keeps a visible answer. An upload only adds: it never removes other documents."""

import hashlib
import html
import io
import json
import logging
import re
import struct
import uuid
import zipfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path, PurePosixPath

from app.adapters.parsers import ParserRouter, read_json
from app.db import Database
from app.logs import log
from app.ports import FileStore
from app.services import kbclean
from app.services.chunking import chunk_blocks
from app.services.documents import DocumentError, DocumentService, detect_type

logger = logging.getLogger(__name__)
MAX_FILES, MAX_UNPACKED = 20_000, 4 * 1024**3  # a ZIP that opens into more than this is refused (a "ZIP bomb")
JUNK = re.compile(r"(^|/)(__MACOSX/|\.|Thumbs\.db$|desktop\.ini$|~\$)")
TEXT_LIKE = {"txt", "md", "html"}
TEXT_FIELDS = ("text", "content", "markdown", "body", "page_content", "chunk", "passage")
PLACE_FIELDS = ("url", "source", "link", "path", "file", "document", "doc_id", "title")
VECTOR_FIELDS = ("embedding", "vector", "embeddings", "values")
NEEDS = {"doc": "Save it as .docx.", "xls": "Save it as .xlsx.", "ppt": "Save it as .pptx.", "rtf": "Save it as .docx.",
         **dict.fromkeys(("png", "jpg", "jpeg", "gif", "webp", "tif", "tiff", "bmp"), "A picture has no text to read."),
         **dict.fromkeys(("rar", "7z", "gz", "tar"), "Pack it as a .zip.")}


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

INSERT_FILE = "INSERT INTO kb_upload_files (id, upload_id, path, size_bytes, storage_key) VALUES (%s,%s,%s,%s,%s)"


def _label(path: str) -> str:
    """A file's path as shown on the page: forward slashes, no control characters, no `.` or `..` steps."""
    parts = [x for x in re.sub(r"[\x00-\x1f]", "", path.replace("\\", "/")).split("/") if x not in ("", ".", "..")]
    return "/".join(parts)[-600:] or "file"


def _pg_array(vector) -> bytes:
    """A real[] as Postgres sends it: dimensions, no NULLs, element type 700 (real), length, first index; then every
    number with its size in front."""
    import numpy as np

    cells = np.empty(len(vector), dtype=[("size", ">i4"), ("value", ">f4")])
    cells["size"], cells["value"] = 4, vector
    return struct.pack(">iiIii", 1, 0, 700, len(vector), 1) + cells.tobytes()


class KbUploads:
    def __init__(self, db: Database, store: FileStore, documents: DocumentService, settings):
        self.db, self.store, self.documents, self.s = db, store, documents, settings
        self.parser = ParserRouter()
        self.step = ""  # what `sort` is doing, for the page

    # ---------- receiving ----------

    def open(self, name: str) -> str:
        upload_id = str(uuid.uuid4())
        with self.db.connection() as conn:
            conn.execute("INSERT INTO kb_uploads (id, name) VALUES (%s, %s)", (upload_id, name.strip()[:200] or "Upload"))
        return upload_id

    def receive(self, upload_id: str, files: list[tuple[str, bytes]]) -> int:
        self._receiving(upload_id)
        rows = []
        for path, data in files:
            self._store(upload_id, path, data, rows)
        self._insert(rows)
        return len(rows)

    def close(self, upload_id: str) -> None:
        self._receiving(upload_id)
        with self.db.connection() as conn, conn.transaction():
            n = conn.execute("SELECT count(*) AS n FROM kb_upload_files WHERE upload_id = %s", (upload_id,)).fetchone()["n"]
            if not n:
                raise DocumentError("no files were uploaded")
            conn.execute("UPDATE kb_uploads SET status = 'checking' WHERE id = %s", (upload_id,))
            conn.execute("INSERT INTO jobs (id, kind, upload_id, priority) VALUES (%s, 'check', %s, 0)", (str(uuid.uuid4()), upload_id))

    def _receiving(self, upload_id: str) -> None:
        self._in(upload_id, "receiving", "this upload is already closed")

    def _in(self, upload_id: str, status: str, otherwise: str) -> dict:
        try:
            uuid.UUID(upload_id)
        except ValueError:
            raise DocumentError("upload not found", 404) from None
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM kb_uploads WHERE id = %s", (upload_id,)).fetchone()
        if not row:
            raise DocumentError("upload not found", 404)
        if row["status"] != status:
            raise DocumentError(otherwise, 409)
        return row

    def _store(self, upload_id: str, path: str, data: bytes, rows: list) -> None:
        """The path is only a label: the stored name is made here, so a name inside an archive can never choose a place."""
        path = _label(path)
        name = PurePosixPath(path).name
        file_id = str(uuid.uuid4())
        ext = re.sub(r"[^\w.]", "", PurePosixPath(name).suffix)[:10]
        key = f"uploads/{upload_id}/{file_id}/{re.sub(r'[^\w-]+', '-', name.removesuffix(ext))[:60] or 'file'}{ext}"
        self.store.put(key, data)
        rows.append((file_id, upload_id, path, len(data), key))

    def _insert(self, rows: list) -> None:
        with self.db.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.executemany(INSERT_FILE, rows)

    # ---------- the check (called by the worker) ----------

    def check(self, upload_id: str) -> None:
        with self.db.connection() as conn:  # a check that was cut off by a restart starts over
            conn.execute("UPDATE kb_uploads SET status = 'checking', error = NULL WHERE id = %s", (upload_id,))
            conn.execute("UPDATE kb_upload_files SET status = 'waiting', plan = '{}' WHERE upload_id = %s AND status = 'ready'", (upload_id,))
        try:
            self.step = "opening archives"
            self._unpack(upload_id)
            self._plan(upload_id)
        except Exception as e:
            with self.db.connection() as conn:
                conn.execute("UPDATE kb_uploads SET status = 'failed', error = %s WHERE id = %s", (str(e)[:500], upload_id))
            raise
        finally:
            self.step = ""
        with self.db.connection() as conn:
            conn.execute("UPDATE kb_uploads SET status = 'decide' WHERE id = %s", (upload_id,))
        log(logger, "upload checked", upload_id=upload_id)

    def _waiting(self, upload_id: str) -> list[dict]:
        with self.db.connection() as conn:
            return conn.execute("SELECT * FROM kb_upload_files WHERE upload_id = %s AND status = 'waiting' ORDER BY path",
                                (upload_id,)).fetchall()

    def _mark(self, file_id, status: str, reason: str | None = None, document_id: str | None = None, plan: dict | None = None) -> None:
        with self.db.connection() as conn:
            conn.execute("UPDATE kb_upload_files SET status = %s, reason = %s, document_id = %s, plan = coalesce(%s, plan) WHERE id = %s",
                         (status, reason, document_id, json.dumps(plan) if plan is not None else None, file_id))

    def _read(self, key: str) -> bytes:
        with self.store.local_path(key) as path:
            return Path(path).read_bytes()

    def _unpack(self, upload_id: str) -> None:
        """Archives, JSON files whose records are pages or passages, and vector files are taken apart."""
        for depth in range(3):  # a ZIP inside a ZIP, and no deeper
            found = False
            for f in self._waiting(upload_id):
                ext = PurePosixPath(f["path"]).suffix.lower()
                if ext not in (".zip", ".npz", ".json", ".jsonl", ".ndjson"):
                    continue
                try:
                    if ext == ".zip":
                        if depth == 2:
                            raise ValueError("A ZIP inside a ZIP inside a ZIP is not opened. Upload it on its own.")
                        if not self._unzip(upload_id, f):
                            self._mark(f["id"], "failed", "Nothing to read inside")
                        found = True
                    elif ext == ".npz":
                        n = self._vectors_file(f["storage_key"])
                        self._mark(f["id"], "opened", f"{n} ready-made vectors")
                    elif made := self._records(upload_id, f):
                        self._mark(f["id"], "opened", f"{made[0]} documents inside" + (f", {made[1]} ready-made vectors" if made[1] else ""))
                except (zipfile.BadZipFile, ValueError, RuntimeError, OSError) as e:
                    self._mark(f["id"], "failed", str(e)[:300])
            if not found:
                break

    def _unzip(self, upload_id: str, f: dict) -> int:
        folder = f["path"].removesuffix(PurePosixPath(f["path"]).suffix)
        rows, too_big, total = [], [], 0
        limit = self.s.max_upload_mb * 1024 * 1024
        with self.store.local_path(f["storage_key"]) as path, zipfile.ZipFile(path) as z:
            members = [m for m in z.infolist() if not m.is_dir() and not JUNK.search(_label(m.filename))]
            if len(members) > MAX_FILES:
                raise ValueError(f"The ZIP holds {len(members)} files; the limit is {MAX_FILES}")
            if sum(m.file_size for m in members) > MAX_UNPACKED:
                raise ValueError("The ZIP opens into more than 4 GB")
            for m in members:
                if m.flag_bits & 0x1:
                    raise ValueError("The ZIP has a password. Upload it without one.")
                with z.open(m) as src:  # the size written in a ZIP can lie, so the reading itself is limited
                    data = src.read(limit + 1)
                total += len(data)
                if total > MAX_UNPACKED:
                    raise ValueError("The ZIP opens into more than 4 GB")
                if len(data) > limit:  # only this file is left out, and the page says so
                    too_big.append((str(uuid.uuid4()), upload_id, _label(f"{folder}/{m.filename}"), m.file_size,
                                    f"Larger than {self.s.max_upload_mb} MB"))
                    continue
                self._store(upload_id, f"{folder}/{m.filename}", data, rows)
        count = len(rows) + len(too_big)
        if not count:
            return 0
        with self.db.connection() as conn, conn.transaction(), conn.cursor() as cur:  # all or nothing: a restart never lists a file twice
            cur.executemany(INSERT_FILE, rows)
            cur.executemany("INSERT INTO kb_upload_files (id, upload_id, path, size_bytes, storage_key, status, reason) VALUES (%s,%s,%s,%s,'','unsupported',%s)", too_big)
            cur.execute("UPDATE kb_upload_files SET status = 'opened', reason = %s WHERE id = %s", (f"{count} files inside", f["id"]))
        return count

    # ---------- ready-made vectors ----------

    def _vectors_file(self, key: str) -> int:
        """Our own export (`export_vectors`): vectors by the hash of their text, and the model that made them."""
        import numpy as np

        with self.store.local_path(key) as path, np.load(path, allow_pickle=False) as z:
            if not {"hashes", "vectors", "model"} <= set(z.files):
                raise ValueError("Not a vector file from this page: it needs `hashes`, `vectors` and `model`")
            model, hashes, vectors = str(z["model"]), z["hashes"].tolist(), z["vectors"].astype("float32")
        if model != self.documents.embedder.name or vectors.ndim != 2 or vectors.shape != (len(hashes), self.documents.embedder.dim):
            raise ValueError(f"These vectors were made with {model} ({vectors.shape[-1]} numbers each); search uses "
                             f"{self.documents.embedder.name} ({self.documents.embedder.dim}). The texts will be embedded here instead.")
        self._keep_vectors(zip(hashes, vectors, strict=True))
        return len(hashes)

    def _keep_vectors(self, pairs) -> None:
        with self.db.connection() as conn, conn.transaction():
            conn.execute("CREATE TEMP TABLE new_vectors (text_hash text, embedding real[]) ON COMMIT DROP")
            # Postgres's binary format: 30,000 vectors in 10 s; written as text they took 3 minutes
            with conn.cursor().copy("COPY new_vectors FROM STDIN (FORMAT BINARY)") as copy:
                copy.write(b"PGCOPY\n\xff\r\n\0" + struct.pack(">ii", 0, 0))
                for h, v in pairs:
                    key, array = str(h).encode(), _pg_array(v)
                    copy.write(struct.pack(">hi", 2, len(key)) + key + struct.pack(">i", len(array)) + array)
                copy.write(struct.pack(">h", -1))
            conn.execute("INSERT INTO kb_vectors (text_hash, model, embedding) SELECT DISTINCT ON (text_hash) text_hash, %s, embedding "
                         "FROM new_vectors ON CONFLICT DO NOTHING", (self.documents.embedder.name,))

    def _records(self, upload_id: str, f: dict) -> tuple[int, int] | None:
        """A JSON file whose records carry text: one document per address, file or title. With a vector on every record the
        passages are kept as they are, and the vectors are used if they really come from our model (checked on a sample)."""
        records = read_json(kbclean.decode(self._read(f["storage_key"]))[0])
        if isinstance(records, dict):  # {"documents": [...]}
            records = next((v for v in records.values() if isinstance(v, list) and v and isinstance(v[0], dict)), [records])
        if not isinstance(records, list) or not records or not all(isinstance(r, dict) for r in records):
            return None
        text = next((k for k in TEXT_FIELDS if sum(isinstance(r.get(k), str) and bool(r[k].strip()) for r in records) > 0.8 * len(records)), None)
        if not text:
            return None
        meta = [{**r, **(r["metadata"] if isinstance(r.get("metadata"), dict) else {})} for r in records]
        place = next((k for k in PLACE_FIELDS if sum(isinstance(r.get(k), str) for r in meta) > 0.8 * len(meta)), None)
        vector = next((k for k in VECTOR_FIELDS if all(isinstance(r.get(k), list) and r[k] for r in records)), None)
        ready = bool(vector) and self._same_model([(r[text], r[vector]) for r in records])
        groups: dict[str, list[dict]] = defaultdict(list)
        for r in meta:
            if isinstance(r.get(text), str) and r[text].strip():
                groups[str(r.get(place) or "") if place else ""].append(r)
        folder, rows = f["path"].removesuffix(PurePosixPath(f["path"]).suffix), []
        for n, (where, items) in enumerate(groups.items(), 1):
            head = items[0]
            info = {"url": next((str(head[k]) for k in ("url", "source", "link") if head.get(k)), ""),
                    "title": str(head.get("title") or "" if place != "title" else where),
                    "type": str(head.get("type") or head.get("page_type") or "")}
            name = re.sub(r"\W+", "-", where)[-80:].strip("-") or f"part-{n}"
            sections = [str(r.get("section") or r.get("heading") or r.get("section_path") or "") for r in items]
            if ready:
                body = "\n".join(json.dumps({"section": s, "text": r[text], **(info if not i else {})}, ensure_ascii=False)
                                 for i, (r, s) in enumerate(zip(items, sections, strict=True)))
                self._store(upload_id, f"{folder}/{name}.passages", body.encode("utf-8"), rows)
            else:
                body = "".join(f"{k.capitalize()}: {re.sub(r'\s+', ' ', v)}\n" for k, v in info.items() if v or k == "title")
                last = None
                for r, s in zip(items, sections, strict=True):
                    body += (f"\n## {s}\n" if s and s != last else "\n") + r[text] + "\n"
                    last = s
                self._store(upload_id, f"{folder}/{name}.txt", body.encode("utf-8"), rows)
        self._insert(rows)
        if ready:
            self._keep_vectors((text_hash(r[text]), r[vector]) for r in records)
        return len(rows), len(records) if ready else 0

    def _same_model(self, pairs: list[tuple[str, list]]) -> bool:
        """Embed five of the texts here: vectors of another model (or of other text) point somewhere else."""
        import numpy as np

        dim = self.documents.embedder.dim
        if any(len(v) != dim for _, v in pairs):
            return False
        sample = pairs[:: max(1, len(pairs) // 5)][:5]
        ours = np.array(self.documents.embedder.embed([t for t, _ in sample]))
        theirs = np.array([v for _, v in sample], dtype=float)
        cos = (ours * theirs).sum(1) / (np.linalg.norm(ours, axis=1) * np.linalg.norm(theirs, axis=1) + 1e-9)
        return bool(cos.min() > 0.97)

    def export_vectors(self) -> bytes:
        """Every vector in use, to load on another machine with the same files (a GPU makes them in minutes)."""
        import numpy as np

        with self.db.connection() as conn:
            rows = conn.execute("SELECT DISTINCT ON (c.embed_hash) c.embed_hash, e.embedding::real[] AS v FROM chunks c "
                                "JOIN chunk_embeddings e ON e.chunk_id = c.id AND e.model = %s WHERE c.active AND c.embed_hash IS NOT NULL",
                                (self.documents.embedder.name,), binary=True).fetchall()
        out = io.BytesIO()
        np.savez_compressed(out, model=self.documents.embedder.name, hashes=np.array([r["embed_hash"] for r in rows], dtype="U64"),
                            vectors=np.array([r["v"] for r in rows], dtype=np.float16).reshape(len(rows), self.documents.embedder.dim))
        return out.getvalue()

    # ---------- what each file is, and what to ask ----------

    def _plan(self, upload_id: str) -> None:
        files = self._waiting(upload_id)
        infos, sites, titles = [], defaultdict(kbclean.Furniture), Counter()
        for n, f in enumerate(files, 1):
            self.step = f"reading files: {n} of {len(files)}"
            if info := self._inspect(f):
                infos.append(info)
                titles[info["title"].lower()] += bool(info["title"])
                if info["type"] in TEXT_LIKE:  # only the counts are kept: thousands of files would fill the memory
                    sites[kbclean.site_of(info["source"])].add(info["source"], self._blocks(info)[0])
        lines = {site: counted.lines() for site, counted in sites.items()}
        self._keep_furniture(lines)
        paths = {f["path"].lower() for f in files}
        taken: dict[str, str] = {}
        plans: list[tuple[dict, dict, list[tuple[str, int]]]] = []
        # files before the records of a JSON file: a page that comes as both is taken from its own file
        for n, info in enumerate(sorted(infos, key=lambda i: (i["from_records"], i["path"])), 1):
            self.step = f"checking files: {n} of {len(infos)}"
            source = info["source"]
            if source in taken:
                self._mark(info["id"], "skipped", f"The same page came as {taken[source]}")
                continue
            try:
                self.documents.check_allowed(info["path"], info["sha"])
                blocks, report = self._blocks(info)
            except (DocumentError, ValueError, KeyError, zipfile.BadZipFile) as e:
                self._mark(info["id"], "failed", str(e)[:300])
                continue
            except Exception as e:  # one broken file never stops the others
                logger.warning("file not readable", extra={"data": {"type": info["type"], "error": type(e).__name__}})
                self._mark(info["id"], "failed", f"The file can't be read ({type(e).__name__})")
                continue
            known = lines.get(kbclean.site_of(source)) or self.documents.site_lines(kbclean.site_of(source))
            cleaned = kbclean.clean(blocks, known, source) if info["type"] != "passages" else kbclean.Cleaned(blocks)
            plan = self._describe(info, blocks, cleaned, report, titles, paths)
            drafts = chunk_blocks(cleaned.blocks, plan["title"], self.s.chunk_target_words, self.s.chunk_max_words)
            if not drafts:
                self._mark(info["id"], "failed", "No text in this file" + (" (a scan? Upload a version with text)" if info["type"] == "pdf" else ""))
                continue
            with self.db.connection() as conn:
                if same := self.documents.find_same(source, info["sha"], info["text_sha"], conn):
                    self._mark(info["id"], "same", "Already in the knowledge base", same)
                    continue
            taken[source] = PurePosixPath(info["path"]).name
            plan.update(passages=len(drafts), words=sum(d.word_count for d in drafts))
            plans.append((info, plan, [(text_hash(d.text if info["type"] == "passages" else d.embed_text), d.word_count) for d in drafts]))
        self.step = "counting the work"
        self._older_copies(plans)
        have = self._have_vectors([h for _, _, hashes in plans for h, _ in hashes])
        with self.db.connection() as conn, conn.transaction(), conn.cursor() as cur:
            for _, plan, hashes in plans:
                todo = {h: w for h, w in hashes if h not in have}
                have |= set(todo)
                plan.update(to_embed=len(todo), words_to_embed=sum(todo.values()))
            cur.executemany("UPDATE kb_upload_files SET status = 'ready', reason = NULL, plan = %s WHERE id = %s",
                            [(json.dumps(plan), info["id"]) for info, plan, _ in plans])

    def _have_vectors(self, hashes: list[str]) -> set[str]:
        with self.db.connection() as conn:
            return {r["h"] for r in conn.execute(
                "SELECT text_hash AS h FROM kb_vectors WHERE model = %s AND text_hash = ANY(%s) UNION "
                "SELECT c.embed_hash FROM chunks c JOIN chunk_embeddings e ON e.chunk_id = c.id AND e.model = %s WHERE c.embed_hash = ANY(%s)",
                (self.documents.embedder.name, hashes, self.documents.embedder.name, hashes)).fetchall()}

    def _describe(self, info: dict, blocks: list, cleaned: kbclean.Cleaned, report: dict, titles: Counter, paths: set[str]) -> dict:
        """What the page shows about a file, the question a person must answer (if any) and a suggestion (if any)."""
        source, text = info["source"], "\n".join(b.text for b in blocks)
        title = kbclean.best_title(info["title"], source, titles[info["title"].lower()])
        kind = kbclean.kind_of(source, info["title"] or title, info["declared"])
        until, starts = kbclean.offer_until(kind, text), kbclean.valid_from(kind, text, date.today())
        plan = {"title": title, "kind": kind, "source": source, "type": info["type"], "sha": info["sha"], "text_sha": info["text_sha"],
                "valid_from": starts.isoformat() if starts else None, "offer_until": until.isoformat() if until else None,
                "folder": self._folder(source), "cleaning": cleaned.report()}
        with self.db.connection() as conn:
            old = conn.execute("SELECT id, title FROM documents WHERE source = %s AND deleted_at IS NULL", (source,)).fetchone()
            named = old or ("/" not in source and conn.execute(
                "SELECT d.id, d.title FROM documents d JOIN document_versions v ON v.id = d.current_version_id WHERE d.deleted_at IS NULL "
                "AND d.purpose = 'knowledge' AND lower(v.filename) = %s LIMIT 1", (source.lower(),)).fetchone())
        if named:
            plan["replaces"] = {"id": str(named["id"]), "title": named["title"]}
        if why := kbclean.why_hold(blocks, cleaned, report.get("lost_characters", 0)):
            plan["question"] = why
        elif info["data"] and self._is_index(info["data"], paths):
            plan["question"] = "This looks like a list of the files in this upload, not something to answer from."
        elif named and "/" not in source:  # a bare file name proves little: "terms.pdf" can be anybody's
            plan["question"] = f"A document with this file name is already there (“{named['title']}”). Is this a new version of it, or another document?"
        elif until and until < date.today():
            plan["suggestion"] = {"code": "ended", "why": f"This offer ended on {until:%d %b %Y}."}
        return plan

    @staticmethod
    def _folder(source: str) -> str:
        path = source.split("://", 1)[-1]
        parts = path.split("/")[1:-1] if "://" in source or path.count("/") else []
        return "/".join(parts[:2])

    @staticmethod
    def _older_copies(plans: list) -> None:
        """Rates or charges under the same name with an older date: a suggestion, never a decision."""
        newest: dict[tuple, str] = {}
        for _, p, _ in plans:
            if p["valid_from"]:
                key = (p["kind"], kbclean.line_key(p["title"]))
                newest[key] = max(newest.get(key, ""), p["valid_from"])
        for _, p, _ in plans:
            latest = newest.get((p["kind"], kbclean.line_key(p["title"])))
            if p["valid_from"] and latest and p["valid_from"] < latest and "question" not in p:
                p["suggestion"] = {"code": "older", "why": f"Valid from {p['valid_from']}; this upload also has one valid from {latest}."}

    def _blocks(self, info: dict) -> tuple[list, dict]:
        options = {"product_prefixes": [p for p in self.s.product_title_prefixes.split("|") if p]}
        with self.store.local_path(info["key"]) as local:
            parsed = self.parser.parse(local, info["type"], options)
        return parsed.blocks, parsed.report

    def _inspect(self, f: dict) -> dict | None:
        path = f["path"]
        try:
            data = self._read(f["storage_key"])
            if not data.strip():
                self._mark(f["id"], "skipped", "The file is empty")
                return None
            ext = PurePosixPath(path).suffix.lower().lstrip(".")
            kind = "passages" if ext == "passages" else detect_type(path, data)
        except DocumentError as e:
            self._mark(f["id"], "unsupported", NEEDS.get(PurePosixPath(path).suffix.lower().lstrip("."), str(e)))
            return None
        meta, body = {}, ""
        if kind in TEXT_LIKE:
            text, _ = kbclean.decode(data)
            if kind == "html":
                m = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
                link = re.search(r"<link[^>]+rel=[\"']canonical[\"'][^>]*href=[\"']([^\"']+)", text, re.I)
                meta, body = {"title": html.unescape(re.sub(r"\s+", " ", m[1])).strip() if m else "", "url": link[1] if link else ""}, text
            else:
                meta, body = kbclean.split_header(text)
                if not meta.get("title") and (m := re.search(r"^#\s+(.+)$", body, re.M)):
                    meta["title"] = m[1].strip()
        elif kind == "passages":
            meta = json.loads(data.decode("utf-8").split("\n", 1)[0])
        return {"id": f["id"], "path": path, "key": f["storage_key"], "type": kind,
                "sha": hashlib.sha256(data).hexdigest(), "text_sha": text_hash(body.strip()) if body.strip() else None,
                "title": meta.get("title") or "", "declared": meta.get("type") or "", "source": meta.get("url") or path,
                "data": data if kind in ("csv", "tsv") and len(data) < 5_000_000 else b"",
                "from_records": kind == "passages" or f"{path.rsplit('/', 1)[0]}.jsonl" in self._opened(f["upload_id"])}

    def _opened(self, upload_id) -> set[str]:
        if getattr(self, "_opened_for", None) != upload_id:
            with self.db.connection() as conn:
                self._opened_paths = {r["path"].rsplit(".", 1)[0] + ".jsonl" for r in conn.execute(
                    "SELECT path FROM kb_upload_files WHERE upload_id = %s AND status = 'opened'", (upload_id,)).fetchall()}
            self._opened_for = upload_id
        return self._opened_paths

    def _keep_furniture(self, sites: dict[str, dict]) -> None:
        with self.db.connection() as conn, conn.transaction(), conn.cursor() as cur:
            for site, lines in sites.items():
                if lines:  # a later upload of one page of the site is cleaned with these too
                    cur.execute("DELETE FROM kb_furniture WHERE site = %s", (site,))
                    cur.executemany("INSERT INTO kb_furniture (site, line, home, files) VALUES (%s,%s,%s,%s)",
                                    [(site, k, home, n) for k, (home, n) in lines.items()])
        self.documents.forget_furniture()

    @staticmethod
    def _is_index(data: bytes, paths: set[str]) -> bool:
        """A table with a column of file names, most of which are files of this very upload."""
        rows = [r.split(",") for r in kbclean.decode(data)[0].split("\n")[1:400] if r.strip()]
        names = [{PurePosixPath(c.strip().strip('"').lower()).name for c in r if "." in c} for r in rows]
        here = {PurePosixPath(p).name for p in paths}
        return len(rows) >= 3 and sum(bool(n & here) for n in names) > 0.5 * len(rows)

    # ---------- the person's part ----------

    def decide(self, upload_id: str, *, decision: str | None, ids: list[str] | None = None, kind: str | None = None,
               folder: str | None = None, suggestion: str | None = None, as_is: bool | None = None) -> int:
        """A decision for some files: by id, or for every file of a kind, a folder or a suggestion. None takes it back."""
        self._in(upload_id, "decide", "this upload is not waiting for decisions")
        if decision not in (None, "use", "separate", "leave"):
            raise DocumentError("decision must be use, separate or leave")
        where, args = "upload_id = %s AND status = 'ready'", [upload_id]
        for value, sql in ((ids, "id = ANY(%s::uuid[])"), (kind, "plan->>'kind' = %s"), (folder, "plan->>'folder' = %s"),
                           (suggestion, "plan->'suggestion'->>'code' = %s")):
            if value is not None:
                where, args = f"{where} AND {sql}", [*args, value]
        if ids is None:  # a group is never a way past a question: those are answered one by one (or by their ids)
            where += " AND NOT plan ? 'question'"
        with self.db.connection() as conn:
            if as_is is not None:
                return conn.execute(f"UPDATE kb_upload_files SET as_is = %s WHERE {where}", (as_is, *args)).rowcount
            return conn.execute(f"UPDATE kb_upload_files SET decision = %s WHERE {where}", (decision, *args)).rowcount

    def start(self, upload_id: str, review_first: bool = False) -> None:
        self._in(upload_id, "decide", "this upload is not waiting for decisions")
        with self.db.connection() as conn, conn.transaction():
            row = conn.execute("SELECT count(*) FILTER (WHERE plan ? 'question' AND decision IS NULL) AS open, "
                               "count(*) FILTER (WHERE decision IS DISTINCT FROM 'leave') AS chosen FROM kb_upload_files "
                               "WHERE upload_id = %s AND status = 'ready'", (upload_id,)).fetchone()
            if row["open"]:
                raise DocumentError(f"{row['open']} files still need your decision", 409)
            if not row["chosen"]:
                raise DocumentError("no file is chosen", 409)
            conn.execute("UPDATE kb_uploads SET status = 'adding', review_first = %s WHERE id = %s", (review_first, upload_id))
            conn.execute("INSERT INTO jobs (id, kind, upload_id, priority) VALUES (%s, 'add', %s, 0)", (str(uuid.uuid4()), upload_id))

    def discard(self, upload_id: str) -> None:
        self._in(upload_id, "decide", "only an upload that has not started can be discarded")
        with self.db.connection() as conn, conn.transaction():
            conn.execute("DELETE FROM kb_upload_files WHERE upload_id = %s", (upload_id,))
            conn.execute("UPDATE kb_uploads SET status = 'discarded', finished_at = now() WHERE id = %s", (upload_id,))
        self.store.delete_prefix(f"uploads/{upload_id}")

    def add(self, upload_id: str) -> None:
        """The chosen files become documents, queued for indexing (called by the worker; safe to run again)."""
        with self.db.connection() as conn:
            conn.execute("UPDATE kb_upload_files SET status = 'left_out', reason = 'You left it out' "
                         "WHERE upload_id = %s AND status = 'ready' AND decision = 'leave'", (upload_id,))
            files = conn.execute("SELECT * FROM kb_upload_files WHERE upload_id = %s AND status = 'ready' ORDER BY path", (upload_id,)).fetchall()
        for n, f in enumerate(files, 1):
            self.step = f"adding documents: {n} of {len(files)}"
            p = f["plan"]
            source, title = p["source"], p["title"]
            if f["decision"] == "separate":
                source, title = f"{source}#{str(f['id'])[:8]}", f"{title} (2)"
            elif p.get("replaces"):  # its document may have been added before documents had a source
                with self.db.connection() as conn:
                    conn.execute("UPDATE documents SET source = %s WHERE id = %s AND source IS NULL", (source, p["replaces"]["id"]))
            tags = {"doc_type": p["kind"], "auto": True, **({"url": source} if "://" in source else {}),
                    **({"offer_until": p["offer_until"]} if p.get("offer_until") else {})}
            status, doc_id = self.documents.adopt(
                source=source, title=title, tags=tags, filename=PurePosixPath(f["path"]).name, file_type=p["type"], key=f["storage_key"],
                size=f["size_bytes"], sha=p["sha"], text_sha=p["text_sha"], priority=kbclean.config()["by_id"][p["kind"]]["order"],
                effective_from=date.fromisoformat(p["valid_from"]) if p.get("valid_from") else None, upload_id=upload_id,
                options={"as_is": True} if f["as_is"] else {})
            self._mark(f["id"], status, {"same": "Already in the knowledge base", "updated": "New version; the old one is kept"}.get(status), doc_id)
        self.step = ""
        with self.db.connection() as conn:
            conn.execute("UPDATE kb_uploads SET status = 'started', finished_at = now() WHERE id = %s", (upload_id,))
        log(logger, "upload started", upload_id=upload_id, documents=len(files))

    def preview(self, file_id: str) -> dict:
        """A file as the agent would read it, and every line cleaning would take out."""
        try:
            uuid.UUID(file_id)
        except ValueError:
            raise DocumentError("file not found", 404) from None
        with self.db.connection() as conn:
            f = conn.execute("SELECT * FROM kb_upload_files WHERE id = %s AND status = 'ready'", (file_id,)).fetchone()
        if not f:
            raise DocumentError("file not found", 404)
        p = f["plan"]
        blocks, _ = self._blocks({"key": f["storage_key"], "type": p["type"]})
        plain = f["as_is"] or p["type"] == "passages"
        cleaned = kbclean.Cleaned(blocks) if plain else kbclean.clean(
            blocks, self.documents.site_lines(kbclean.site_of(p["source"])), p["source"])
        drafts = chunk_blocks(cleaned.blocks, p["title"], self.s.chunk_target_words, self.s.chunk_max_words)
        return {"title": p["title"], "count": len(drafts), "removed_count": len(cleaned.removed),
                "passages": [{"section_path": d.section_path, "text": d.text} for d in drafts[:20]],
                "removed": [{"text": t[:300], "why": why} for t, why in cleaned.removed[:200]]}

    def put_live(self, upload_id: str) -> int:
        """After a review: every ready document of the upload is used for answers from now on."""
        with self.db.connection() as conn:
            rows = conn.execute("SELECT document_id, version_no FROM document_versions v JOIN documents d ON d.id = v.document_id "
                                "WHERE v.upload_id = %s AND v.status = 'ready' AND d.deleted_at IS NULL", (upload_id,)).fetchall()
        for r in rows:
            self.documents.activate(str(r["document_id"]), r["version_no"])
        with self.db.connection() as conn:  # those still being embedded go live as they get ready
            conn.execute("UPDATE kb_uploads SET review_first = false WHERE id = %s", (upload_id,))
        return len(rows)
