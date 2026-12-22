#!/bin/sh
set -eu
# Optional BuildKit input; no certificate/private key is taken from the build context.
bundle=/run/secrets/corporate_ca
if [ -s "$bundle" ]; then
    # Debian expects one PEM certificate per .crt file. AU's file can be a chain.
    awk '/-----BEGIN CERTIFICATE-----/ { n++; file=sprintf("/usr/local/share/ca-certificates/au-corporate-%02d.crt",n) } n { print > file }' "$bundle"
    valid=0
    for certificate in /usr/local/share/ca-certificates/au-corporate-*.crt; do
        if openssl x509 -checkend 0 -noout -in "$certificate"; then
            valid=$((valid + 1))
        else
            rm -f "$certificate"
        fi
    done
    [ "$valid" -gt 0 ] || { echo 'No valid corporate CA certificates'; exit 1; }
    update-ca-certificates
fi
