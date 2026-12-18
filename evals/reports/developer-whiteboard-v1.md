# Developer Agent on whiteboard-v1: baseline vs. pipeline

Resolved: every hidden fail-to-pass test and every pass-to-pass test passes, with the repo's own test files restored.

| Mode | Tasks | Resolve rate | Cost per task | Cost per resolved | Tokens in / out per task | Mean time | Cascaded |
| --- | --- | --- | --- | --- | --- | --- | --- |
| baseline | 24 | 100% | $0.0000 | $0.0000 | 27,305 / 10,075 | 340 s | 0% |
| pipeline | 24 | 100% | $0.0000 | $0.0000 | 24,609 / 10,114 | 335 s | 0% |

| Task | Mode | Resolved | Outcome | Tiers | Cost | Time |
| --- | --- | --- | --- | --- | --- | --- |
| wb-001 | baseline | yes | collected | small | $0.0000 | 111 s |
| wb-002 | baseline | yes | collected | small | $0.0000 | 163 s |
| wb-003 | baseline | yes | collected | small | $0.0000 | 106 s |
| wb-004 | baseline | yes | collected | small | $0.0000 | 599 s |
| wb-005 | baseline | yes | collected | small | $0.0000 | 733 s |
| wb-006 | baseline | yes | collected | small | $0.0000 | 163 s |
| wb-007 | baseline | yes | collected | small | $0.0000 | 436 s |
| wb-008 | baseline | yes | collected | small | $0.0000 | 533 s |
| wb-009 | baseline | yes | collected | small | $0.0000 | 450 s |
| wb-010 | baseline | yes | collected | small | $0.0000 | 217 s |
| wb-011 | baseline | yes | collected | small | $0.0000 | 126 s |
| wb-012 | baseline | yes | collected | small | $0.0000 | 138 s |
| wb-013 | baseline | yes | collected | small | $0.0000 | 428 s |
| wb-014 | baseline | yes | collected | small | $0.0000 | 403 s |
| wb-015 | baseline | yes | collected | small | $0.0000 | 177 s |
| wb-016 | baseline | yes | collected | small | $0.0000 | 205 s |
| wb-017 | baseline | yes | collected | small | $0.0000 | 381 s |
| wb-018 | baseline | yes | collected | small | $0.0000 | 250 s |
| wb-019 | baseline | yes | collected | small | $0.0000 | 198 s |
| wb-020 | baseline | yes | collected | small | $0.0000 | 183 s |
| wb-021 | baseline | yes | collected | small | $0.0000 | 585 s |
| wb-022 | baseline | yes | collected | small | $0.0000 | 245 s |
| wb-023 | baseline | yes | collected | small | $0.0000 | 1099 s |
| wb-024 | baseline | yes | collected | small | $0.0000 | 233 s |
| wb-001 | pipeline | yes | collected | small | $0.0000 | 123 s |
| wb-002 | pipeline | yes | collected | small | $0.0000 | 205 s |
| wb-003 | pipeline | yes | collected | small | $0.0000 | 346 s |
| wb-004 | pipeline | yes | collected | small | $0.0000 | 341 s |
| wb-005 | pipeline | yes | collected | small | $0.0000 | 190 s |
| wb-006 | pipeline | yes | collected | small | $0.0000 | 188 s |
| wb-007 | pipeline | yes | collected | small | $0.0000 | 268 s |
| wb-008 | pipeline | yes | collected | small | $0.0000 | 363 s |
| wb-009 | pipeline | yes | collected | small | $0.0000 | 459 s |
| wb-010 | pipeline | yes | collected | small | $0.0000 | 219 s |
| wb-011 | pipeline | yes | collected | small | $0.0000 | 136 s |
| wb-012 | pipeline | yes | collected | small | $0.0000 | 387 s |
| wb-013 | pipeline | yes | collected | small | $0.0000 | 630 s |
| wb-014 | pipeline | yes | collected | small | $0.0000 | 593 s |
| wb-015 | pipeline | yes | collected | small | $0.0000 | 134 s |
| wb-016 | pipeline | yes | collected | small | $0.0000 | 141 s |
| wb-017 | pipeline | yes | collected | small | $0.0000 | 133 s |
| wb-018 | pipeline | yes | collected | small | $0.0000 | 612 s |
| wb-019 | pipeline | yes | collected | small | $0.0000 | 1080 s |
| wb-020 | pipeline | yes | collected | small | $0.0000 | 325 s |
| wb-021 | pipeline | yes | collected | small | $0.0000 | 460 s |
| wb-022 | pipeline | yes | collected | small | $0.0000 | 146 s |
| wb-023 | pipeline | yes | collected | small | $0.0000 | 417 s |
| wb-024 | pipeline | yes | collected | small | $0.0000 | 147 s |
