
### A. Complete question: end of turn

| engine | ok | p50 | p90 | mean |
|---|---|---|---|---|
| builtin | 8/8 | 671 ms | 685 ms | 671 ms |
| pipecat_silence_classify_none | 8/8 | 716 ms | 718 ms | 696 ms |
| pipecat_smart_turn_classify_none | 8/8 | 354 ms | 2701 ms | 926 ms |

### B. Pause inside a question (should stay one turn)

| engine | ok | p50 | p90 | mean | connector | no_connector | 600 ms | 900 ms | 1200 ms |
|---|---|---|---|---|---|---|---|---|---|
| builtin | 15/24 | 1014 ms | 1451 ms | 1014 ms | 9/12 | 6/12 | 7/8 | 4/8 | 4/8 |
| pipecat_silence_classify_none | 12/24 | 681 ms | 700 ms | 657 ms | 9/12 | 3/12 | 4/8 | 4/8 | 4/8 |
| pipecat_smart_turn_classify_none | 18/24 | 369 ms | 2673 ms | 1106 ms | 9/12 | 9/12 | 6/8 | 6/8 | 6/8 |

Not as expected: **builtin**: B_p_fd_rates_900, B_p_fd_rates_1200, B_p_interest_900, B_p_interest_1200, B_p_senior_900, B_p_senior_1200, B_p_hi_aur_600, B_p_hi_aur_900, B_p_hi_aur_1200; **pipecat_silence_classify_none**: B_p_fd_rates_600, B_p_fd_rates_900, B_p_fd_rates_1200, B_p_interest_600, B_p_interest_900, B_p_interest_1200, B_p_senior_600, B_p_senior_900, B_p_senior_1200, B_p_hi_aur_600, B_p_hi_aur_900, B_p_hi_aur_1200; **pipecat_smart_turn_classify_none**: B_p_senior_600, B_p_senior_900, B_p_senior_1200, B_p_hi_aur_600, B_p_hi_aur_900, B_p_hi_aur_1200

### C. Backchannel while the agent talks (should NOT stop it)

| engine | ok | stopped | ducked |
|---|---|---|---|
| builtin | 0/6 | 6 | 3 |
| builtin_none | 6/6 | 0 | 3 |
| pipecat_silence_classify_none | 6/6 | 0 | 3 |
| pipecat_smart_turn_classify_none | 6/12 | 6 | 6 |
| pipecat_smart_turn_pipecat_none | 4/6 | 2 | 0 |

Not as expected: **builtin**: C_b_haan, C_b_hmm, C_b_okay, C_b_achha, C_b_ji, C_b_right; **pipecat_smart_turn_classify_none**: C_b_haan, C_b_hmm, C_b_okay, C_b_achha, C_b_ji, C_b_right; **pipecat_smart_turn_pipecat_none**: C_b_okay, C_b_achha

### D. Real interruption (should stop it fast)

| engine | ok | stopped | ducked | stop_p50 | stop_max | answered |
|---|---|---|---|---|---|---|
| builtin | 5/6 | 5 | 5 | 2051 ms | 2160 ms | 3 |
| builtin_none | 1/6 | 1 | 5 | 1176 ms | 1176 ms | 3 |
| pipecat_silence_classify_none | 1/6 | 1 | 5 | 1241 ms | 1241 ms | 3 |
| pipecat_smart_turn_classify_none | 5/12 | 5 | 10 | 1944 ms | 1960 ms | 6 |
| pipecat_smart_turn_pipecat_none | 5/6 | 5 | 0 | 382 ms | 413 ms | 3 |

Not as expected: **builtin**: D_i_ruko; **builtin_none**: D_i_ruko, D_i_stop, D_i_nahi, D_i_sorry, D_i_actually; **pipecat_silence_classify_none**: D_i_ruko, D_i_stop, D_i_nahi, D_i_sorry, D_i_actually; **pipecat_smart_turn_classify_none**: D_i_ruko, D_i_ruko, D_i_wait, D_i_stop, D_i_nahi, D_i_sorry, D_i_actually; **pipecat_smart_turn_pipecat_none**: D_i_stop

### E. Noise while the agent talks (should NOT stop it)

| engine | ok | stopped | ducked |
|---|---|---|---|
| builtin | 0/5 | 5 | 1 |
| builtin_none | 5/5 | 0 | 1 |
| builtin_offline-hush | 5/5 | 0 | 1 |
| builtin_offline-rnnoise | 5/5 | 0 | 1 |
| pipecat_silence_classify_none | 5/5 | 0 | 1 |
| pipecat_smart_turn_classify_none | 5/10 | 5 | 2 |
| pipecat_smart_turn_classify_offline-hush | 5/5 | 0 | 1 |
| pipecat_smart_turn_classify_offline-rnnoise | 5/5 | 0 | 1 |
| pipecat_smart_turn_pipecat_none | 4/5 | 1 | 0 |

Not as expected: **builtin**: E_n_babble, E_n_cough, E_n_slam, E_n_clicks, E_n_pink; **pipecat_smart_turn_classify_none**: E_n_babble, E_n_cough, E_n_slam, E_n_clicks, E_n_pink; **pipecat_smart_turn_pipecat_none**: E_n_babble

### F. Noise while listening (should NOT start a turn)

| engine | ok | false_turns |
|---|---|---|
| builtin | 5/5 | 0 |
| builtin_offline-hush | 5/5 | 0 |
| builtin_offline-rnnoise | 5/5 | 0 |
| pipecat_silence_classify_none | 5/5 | 0 |
| pipecat_smart_turn_classify_none | 5/5 | 0 |
| pipecat_smart_turn_classify_offline-hush | 5/5 | 0 |
| pipecat_smart_turn_classify_offline-rnnoise | 5/5 | 0 |

### G. Question with noise under it (10 / 5 dB)

| engine | ok | p50 | p90 | mean |
|---|---|---|---|---|
| builtin | 16/16 | 2697 ms | 2717 ms | 1705 ms |
| builtin_offline-hush | 16/16 | 700 ms | 2795 ms | 1325 ms |
| builtin_offline-rnnoise | 16/16 | 2744 ms | 2842 ms | 1727 ms |
| pipecat_smart_turn_classify_none | 16/16 | 1091 ms | 2701 ms | 1359 ms |
| pipecat_smart_turn_classify_offline-hush | 16/16 | 389 ms | 2670 ms | 814 ms |
| pipecat_smart_turn_classify_offline-rnnoise | 15/16 | 420 ms | 2717 ms | 997 ms |

Not as expected: **pipecat_smart_turn_classify_offline-rnnoise**: G_q_en_fd_n_babble_10
