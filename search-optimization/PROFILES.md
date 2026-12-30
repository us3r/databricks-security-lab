# Query profiles: one search with and without the SUBSTRING index

Five profiles read in the Databricks UI on December 30, 2026. Order comments table, 1.5 billion rows, 256 files. Times are UTC. Sizes are as the UI shows them (1 GB = 2^30 bytes). Values marked with * are subtractions, everything else is shown in the profile.

I built the SUBSTRING index twice, on December 29 and again on December 30. [RECHECK.md](RECHECK.md) has the plans and the timeline.

## The same UUID in four runs

```sql
SELECT count(*) AS hits, max(event_date) AS last
FROM so_large
WHERE search_substring(message, '7d3f0c52-9b1e-4e6a-8f27-5a90c1d4be36');
```

| | Dec 29, 18:19:53 | Dec 30, 11:58:02 | Dec 30, 11:58:35 | Dec 30, 12:22:04 |
|---|---:|---:|---:|---:|
| Index build | first | second | second | second, index not used |
| Cache | warm | cold | warm | warm |
| N-grams in the index filter | 3 | 32 | 3 | no index scan |
| Index files read / pruned | 96 / 0 | 96 / 0 | 96 / 0 | |
| Index row groups read | 172 of 181 | 181 of 181 | 172 of 181 | |
| Index rows scanned | 48,787,946 | 48,787,946 | 48,787,946 | |
| Index rows returned | 3 | 15,109* | 3 | |
| Size of index files | 15.13 GB | 15.13 GB | 15.13 GB | |
| Index cache hits | 563.13 MB | 20.50 MB | 15.15 GB | |
| Index cache misses | 0 | 15.16 GB | 0 | |
| Index scan, task time | 142 ms | 1.68 min | 297 ms | |
| Table files read | 1 of 256 | 1 of 256 | 1 of 256 | 256 of 256 |
| Table rows scanned | 4,987,518 | 4,987,518 | 4,987,518 | 1,500,000,056 |
| Table scan, task time | 322 ms | 334 ms | 321 ms | 1.75 min |
| Total time | 0.82 s | 8.29 s | 1.15 s | 8.77 s |

- The UI rounds the index rows of the 11:58:02 run to 15.11 K. The query read 15,110 rows and the table scans returned 1 and 0, which leaves 15,109.
- The two runs on December 30 with the index differ in both cache and number of n-grams. The time difference cannot be assigned to one of them.
- The three n-grams were the same on both days: 6707, 14806 and 16685. They are part of the 32.

## A word that is not in the data

```sql
SELECT count(*) AS hits, max(event_date) AS last
FROM so_large
WHERE search_word(message, 'mimikatz');
```

December 30, 12:04:04, WORD index:

| | |
|---|---:|
| Index files read / pruned | 41 / 0 |
| Index row groups read | 42 of 42 |
| Index rows scanned | 4,843,954 |
| Index rows returned | 0 |
| Size of index files | 2.22 GB |
| Index cache hits | 12.57 MB |
| Index scan, task time | 26 ms |
| Table files read | 0* |
| Total time | 0.58 s |

## Open: index cache hits

The two warm UUID runs read the same number of index files and row groups and scanned the same number of index rows. The index scan reported about 27 times as many cache-hit bytes on December 30. I do not know why. [RECHECK.md](RECHECK.md#hypothesis-the-first-search-and-the-cache) has what I know so far.
