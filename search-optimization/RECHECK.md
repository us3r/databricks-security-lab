# Is the SUBSTRING index used?

I built the SUBSTRING index twice on the same 1.5-billion-row TPC-H order comments table. Both times the index appeared in the plan for a UUID search and later disappeared.

On December 30 the execution profiles showed three strategies for the same UUID. The first index scan filtered on 32 n-grams, the next on three. The later run read all 256 table files without an index scan.

With a warm cache the median was 0.92 s across five runs with the index and 8.61 s across 14 full scans, all between 11:41 and 12:55 UTC that day. After the change, none of 219 sampled SUBSTRING plans used the index. All 73 WORD control plans still used theirs.

I do not know what triggered either change. The [maintenance history](#maintenance-of-the-index) shows that the index was clustered shortly before it left the plans on December 30. After that, [none of 122 different queries](#is-the-substring-index-still-eligible-after-clustering) used it.

## The two statements

The plan checks and the timed searches have the same `WHERE` and a different `SELECT`:

```sql
-- plan checks
EXPLAIN FORMATTED
SELECT count(*) FROM so_large WHERE <predicate>;

-- timed searches and profiles
SELECT count(*) AS hits, max(event_date) AS last FROM so_large WHERE <predicate>;
```

I monitored index selection with `COUNT(*)` queries. The timed searches also returned `MAX(event_date)`. The time windows of the plan changes apply to the sampled plans only. The profiles show what the timed queries executed. Some of the December 29 checks used `EXPLAIN` without `FORMATTED`. The December 30 statements are in [QUERIES.md](QUERIES.md).

## Checks

Order comments table, 1.5 billion rows, 256 files, Databricks SQL 2026.49. Table and index names are shortened, and the output is cut to the lines that matter.

| Check (UTC) | SUBSTRING in the plan | WORD in the plan |
|---|---|---|
| December 29, 18:30 | yes | yes |
| December 29, 19:07 | no | yes |
| December 29, 19:41 | no | yes |
| December 29, 20:47 | no | yes |
| December 30, 06:35 | no | yes |

The SUBSTRING column is the same UUID search each time. The WORD column is a search for a rare or absent word. I do not know why the engine stopped using the index.

## 1. The indexes exist and are current

```sql
DESCRIBE TABLE EXTENDED so_large;             -- index names are under "# Indexes"
DESCRIBE INDEX `<index name from the list>`;
DESCRIBE HISTORY so_large;
```

| Property | SUBSTRING | WORD |
|---|---|---|
| Columns | `message` | `message` |
| Tokenizer | `{"techniques": "ngram", "parameter": "5"}` | `{"techniques": "split", "parameter": "3"}` |
| Size | 15.1 GiB | 2.2 GiB |
| Latest table version indexed | 0 | 0 |
| Staleness Percentage | 0 | 0 |

The history has one entry, version 0, `CREATE TABLE AS SELECT`. The table is managed Delta, clustered by `event_date`, with `delta.enableRowTracking = true` and predictive optimization enabled.

## 2. The plans

### The same UUID search, with and without the index

```sql
EXPLAIN
SELECT count(*) FROM so_large
WHERE search_substring(message, '7d3f0c52-9b1e-4e6a-8f27-5a90c1d4be36');
```

Both plans are from this statement on version 0 of the table. `...` marks what I left out, and the indentation is reduced.

December 29, 18:29 UTC, the index is used:

```text
+- PhotonUnion Generic
   :- PhotonProject
   :  +- PhotonFilter (_metadata.base_row_id > 1495013917)
   :     +- ...
   :        +- PhotonScan parquet so_large[message, ...]
   +- PhotonProject
      +- PhotonFilter (_metadata.base_row_id <= 1495013917)
         +- ...
            +- PhotonScan parquet so_large[message, ...]
               +- Subquery
                  +- ...
                     +- PhotonFilter (((term_count = 3) AND (octet_length(intersection) > 0)) OR (term_count > 3))
                        +- ...
                           +- PhotonScan parquet __databricks_internal_index_table_..._search_index_ngram_message_...[path,pattern,bitmap,bitmap_id] DataFilters: [pattern IN (6707,14806,16685)], ...
```

December 30, 11:16 UTC, the index is not used:

```text
+- PhotonProject
   +- PhotonScan parquet so_large[message] DataFilters: [search_substring(message, [7d3f0c52-9b1e-4e6a-8f27-5a90c1d4be36], case => sensitive)], ...
```

The first plan reads the index in a subquery before it reads the table. In the second there is one scan of the table and no index.

### The WORD index on the same table

December 30. This index is still used, and the plan has a subquery that reads it:

```sql
EXPLAIN FORMATTED
SELECT count(*) FROM so_large WHERE search_word(message, 'mimikatz');
```

```text
Subquery:1 Hosting operator id = 5 Hosting Expression = base_row_id IN subquery

(18) PhotonScan parquet __databricks_internal_index_table_..._search_index_split_message_...
RequiredDataFilters: [(pattern = mimikatz)]
```

## 3. Files read and time

December 30, 06:35 UTC, median of three timed searches (the second statement above), compilation plus execution. Files come from the query history. The index column comes from the `COUNT(*)` plan.

| Query | Index in the plan | Files read | Time |
|---|---|---|---|
| `search_substring(message, '<uuid>')` | none | 256 | 9.24 s |
| `message LIKE '%zqtimeout%'` | none | 256 | 7.58 s |
| `search_word(message, 'mimikatz')` | `split` | 41 | 0.95 s |

## 4. Other tables

SUBSTRING in the plan for four patterns: a full UUID, its first 13 characters, a word that is not in the data and a UUID that is not in the data. The results were the same on December 29 at 19:41 and on December 30.

| Table | Patterns that used it |
|---|---|
| Windows events | 4 of 4 |
| Command lines | 1 of 4 (the full UUID, which is in the data) |
| Mixed logs | 0 of 4 |
| Order comments | 0 of 4 |

## 5. Second build, December 30

I disabled SUBSTRING on the Order comments table at 11:41 UTC, enabled it again and saved the plans every 30 seconds until 12:58. WORD was not changed. The index was used again, and after about 23 minutes the plans went back to a full scan. I do not know the reason for either change.

### Timed runs and sampled plans

Both frames are about the same UUID. "Timed runs" is what the timed queries executed, from the profiles. "Sampled plans" is the `COUNT(*)` plan, sampled about every 30 seconds. A dashed box is the interval between two samples, with the change somewhere inside it.

```mermaid
flowchart TB
    subgraph T["Timed runs (profiles)"]
        direction TB
        A["<b>11:58:02</b><br/>Index, 32 n-grams<br/>Index rows: 15.11 K<br/>Table files: 1 of 256<br/>8.29 s, cold cache"]
        B["<b>11:58:35</b><br/>Index, 3 n-grams<br/>Index rows: 3<br/>Table files: 1 of 256<br/>1.15 s, warm cache"]
        C["<b>12:22:04</b><br/>Full scan, no index<br/>Table files: 256 of 256<br/>8.77 s, warm cache"]
        A --> B --> C
    end
    subgraph P["Sampled plans (EXPLAIN)"]
        direction TB
        P1["<b>11:58:29 to 11:58:31</b><br/>Index, 32 n-grams"]
        W1(["No sample between<br/>11:58:31.6 and 11:58:59.3"])
        P2["<b>11:58:59 to 12:21:29</b><br/>Index, 3 n-grams"]
        W2(["No sample between<br/>12:21:29.2 and 12:21:59.2"])
        P3["<b>12:21:59 to 12:58</b><br/>Full scan, no index"]
        P1 -.-> W1 -.-> P2 -.-> W2 -.-> P3
    end
    classDef index fill:#1f6feb,stroke:#0b3d91,color:#ffffff
    classDef scan fill:#b35900,stroke:#7a3d00,color:#ffffff
    classDef between fill:#eaeef2,stroke:#57606a,color:#1f2328,stroke-dasharray:5 4
    class A,B,P1,P2 index
    class C,P3 scan
    class W1,W2 between
    style T fill:none,stroke:#57606a
    style P fill:none,stroke:#57606a
```

The intervals for each search, by the start time of the `EXPLAIN` statement:

| Search | Many to three n-grams | Three n-grams to no index |
|---|---|---|
| `search_substring`, UUID in the data | 32 to 3, 11:58:31.6 to 11:58:59.3 | 12:21:29.2 to 12:21:59.2 |
| `search_substring`, UUID not in the data | 32 to 3, 11:58:32.8 to 11:59:00.5 | 12:21:30.4 to 12:22:00.4 |
| `LIKE '%zqtimeout%'` | 5 to 3, 11:58:32.4 to 11:59:00.1 | 12:21:30.1 to 12:22:00.0 |

After that I sampled each of the three searches 73 times, until 12:58. None of the 219 plans used the SUBSTRING index. The control, `search_word(message, 'mimikatz')`, used the WORD index in 73 of 73. These are plans, not timed searches.

### Maintenance of the index

Predictive optimization maintains the index in the background. Its history is in a system table:

```sql
SELECT start_time, end_time, table_name, operation_type, operation_status, operation_metrics
FROM system.storage.predictive_optimization_operations_history
WHERE start_time >= '2026-12-29'
ORDER BY start_time;
```

All operations reported for the table and its two indexes, in UTC. All of them were successful. I read the history on December 30 at 15:36, and later entries are possible.

| Date | Start | End | Object | Operation | Files |
|---|---|---|---|---|---|
| Dec 29 | 18:12:48.2 | 18:15:36.7 | WORD | REFRESH_INDEX, regular | |
| Dec 29 | 18:13:11.2 | 18:13:18.0 | WORD | REFRESH_INDEX, delete | |
| Dec 29 | 18:13:41.9 | 18:13:48.3 | SUBSTRING | REFRESH_INDEX, delete | |
| Dec 29 | 18:14:11.6 | 18:17:57.1 | SUBSTRING | REFRESH_INDEX, regular | |
| Dec 29 | 18:31:23.2 | 18:31:57.5 | WORD | CLUSTERING | 14 removed, 39 added |
| Dec 29 | 18:32:01.9 | 18:34:25.5 | SUBSTRING | CLUSTERING | 88 removed, 283 added |
| Dec 29 | 18:44:02.6 | 18:44:09.5 | WORD | REFRESH_INDEX, regular | |
| Dec 29 | 18:44:02.6 | 18:44:11.1 | SUBSTRING | REFRESH_INDEX, regular | |
| Dec 29 | 19:19:43.9 | 19:20:31.4 | table | ANALYZE | 256 scanned |
| Dec 29 | 19:35:06.7 | 19:35:16.6 | WORD | ANALYZE | 41 scanned |
| Dec 29 | 19:35:19.5 | 19:35:38.0 | SUBSTRING | ANALYZE | 291 scanned |
| Dec 30 | 11:49:02.9 | 11:58:10.4 | SUBSTRING | REFRESH_INDEX, regular | |
| Dec 30 | 11:49:57.3 | 11:50:14.1 | SUBSTRING | REFRESH_INDEX, delete | |
| Dec 30 | 12:14:50.8 | 12:15:13.9 | SUBSTRING | ANALYZE | 96 scanned |
| Dec 30 | 12:18:52.9 | 12:21:22.5 | SUBSTRING | CLUSTERING | 90 removed, 285 added |

Clustering added the same number of SUBSTRING index files after both builds:

| SUBSTRING index files | December 29 | December 30 |
|---|---:|---:|
| Before | 96 | 96 |
| Removed | 88 | 90 |
| Added | 283 | 285 |
| Net increase | 195 | 195 |
| After | 291 | 291* |

\* An estimate, 96 - 90 + 285. On December 29 the later ANALYZE scanned 291 files.

The diagram is for the existing UUID on December 30. The lines show order in time and nothing else.

```mermaid
flowchart TB
    subgraph G1["Fewer n-grams"]
        direction TB
        M1[["<b>11:49:03 to 11:58:10</b><br/>REFRESH_INDEX"]]
        P1["<b>11:58:29 to 11:58:31</b><br/>Plans: index, 32 n-grams"]
        W1(["No sample between<br/>11:58:31.6 and 11:58:59.3"])
        P2["<b>11:58:59 to 12:14:29</b><br/>Plans: index, 3 n-grams"]
        M1 --- P1 --- W1 --- P2
    end
    subgraph G2["Index no longer selected"]
        direction TB
        M2[["<b>12:14:51 to 12:15:14</b><br/>ANALYZE<br/>96 files scanned"]]
        P3["<b>12:14:59 to 12:18:29</b><br/>Plans: index, 3 n-grams"]
        M3[["<b>12:18:53 to 12:21:22</b><br/>CLUSTERING<br/>96 to about 291 files"]]
        P4["<b>12:18:59 to 12:21:29</b><br/>Plans: index, 3 n-grams<br/>5 during clustering, 1 after"]
        W2(["No sample between<br/>12:21:29.2 and 12:21:59.2"])
        P5["<b>12:21:59 to 12:58</b><br/>Plans: full scan"]
        M2 --- P3 --- M3 --- P4 --- W2 --- P5
    end
    G1 --- G2
    classDef maint fill:#6e40c9,stroke:#3c1e70,color:#ffffff
    classDef index fill:#1f6feb,stroke:#0b3d91,color:#ffffff
    classDef scan fill:#b35900,stroke:#7a3d00,color:#ffffff
    classDef between fill:#eaeef2,stroke:#57606a,color:#1f2328,stroke-dasharray:5 4
    class M1,M2,M3 maint
    class P1,P2,P3,P4 index
    class P5 scan
    class W1,W2 between
    style G1 fill:none,stroke:#57606a
    style G2 fill:none,stroke:#57606a
```

Purple is maintenance, blue is a plan with the index, orange is a full scan and a dashed box is the interval between two samples.

Time from the end of clustering (12:21:22.466) to the start of the `EXPLAIN` statement, calculated before rounding:

| Search | Last plan with the index | First plan without it |
|---|---:|---:|
| `search_substring`, UUID in the data | 6.8 s | 36.8 s |
| `LIKE '%zqtimeout%'` | 7.6 s | 37.5 s |
| `search_substring`, UUID not in the data | 8.0 s | 37.9 s |

- All three SUBSTRING searches had plans with the index throughout clustering, in five samples each.
- Each search had one more plan with the index after clustering completed.
- The first plans without the index started less than 38 seconds after clustering completed.
- The WORD control used its index in every sample, from 11:40 to 12:58.
- ANALYZE ended more than six minutes before the index left the plans. The plans did not change in between.
- No reported operation overlaps the drop from 32 n-grams to three. The refresh ended 21.1 s before the last plan with 32 for the UUID in the data.
- On December 29 I only know that the index left the plans between 18:30 and 19:07. That window is much wider. It contains the clustering and also a regular refresh at 18:44.

Across two builds, automatic clustering was followed by the optimizer no longer selecting the SUBSTRING index. Both builds started with 96 index files and appear to have reached 291 after clustering.

That makes clustering the leading hypothesis for the loss of the index. It is not proof. The history does not show whether file count, physical layout, updated metadata, optimizer cost estimates or something else explains the change. The WORD index on the same table was also clustered on December 29, from 16 to 41 files, and is still used.

The drop from all n-grams to three is a separate observation, and I have no explanation for it.

### Is the SUBSTRING index still eligible after clustering?

After clustering, I could not find a query that used the SUBSTRING index on this table.

These are `EXPLAIN FORMATTED` checks from December 30, 16:11 to 16:20 UTC. No search was run and nothing was changed. The baseline was this query, and I varied the predicate, the date range and the selected columns:

```sql
EXPLAIN FORMATTED
SELECT count(*) AS hits, max(event_date) AS last
FROM so_large
WHERE search_substring(message, '7d3f0c52-9b1e-4e6a-8f27-5a90c1d4be36');
```

| Check | SUBSTRING in the plan |
|---|---:|
| Order comments, all distinct queries | 0 of 122 |
| 105 of these predicates, Order comments | 0 of 105 |
| The same 105 predicates, Windows events | 77 of 105 |
| 9 predicates that used the index on December 29 at 18:30, again at 19:07 to 19:08 | 0 of 9 |
| 8 different `SELECT` lists for the same UUID | 0 of 8 |
| 10 date ranges for the same UUID, from one day to the full history | 0 of 10 |

The 105 predicates are part of the 122 queries. They cover patterns from 4 to 45 characters, rare, absent and common text, and `search_substring`, `contains`, `startswith`, `endswith`, `LIKE`, `ILIKE`, `RLIKE` and `instr`. Patterns of 4 and 5 characters, `startswith`, `LIKE 'x%'` and `instr` did not use the index on Windows events either.

This does not prove that no query can use the index.

#### The WORD index as a control

The WORD index on the same column was still used, but not for every search:

```sql
EXPLAIN FORMATTED
SELECT count(*) AS hits, max(event_date) AS last
FROM so_large
WHERE event_date BETWEEN DATE '<from>' AND DATE '<to>'
  AND search_word(message, 'mimikatz');
```

| Date range around May 5, 1996 | `mimikatz`, not in the data | `requests`, in about 227 million rows |
|---|---|---|
| 1 and 7 days | not used | not tested |
| 30 to 55 days | not used | not used |
| 60 to 90 days | used | not used |
| 180 days to 4 years | used | not tested |
| No date filter | used | not used |

The choice changes between 55 and 60 days of data. That fits a decision that depends on how much of the table has to be read and how common the word is. The plans do not show the cost, and I do not know whether WORD and SUBSTRING follow the same rules.

#### Files in the indexes

Clustering writes smaller files. Sizes come from the operation metrics:

| Clustering | Average removed | Average added | Files before | Files after | Net |
|---|---:|---:|---:|---:|---:|
| Order comments, SUBSTRING, first build | 163.4 MiB | 50.8 MiB | 96 | 291 | +195 |
| Order comments, SUBSTRING, second build | 163.8 MiB | 51.7 MiB | 96 | 291* | +195 |
| Order comments, WORD | 146.4 MiB | 52.6 MiB | 16* | 41 | +25 |
| Mixed logs, SUBSTRING | 154.9 MiB | 49.6 MiB | 122* | 328 | +206 |
| Windows events, SUBSTRING | 200.3 MiB | 54.8 MiB | 6* | 22 | +16 |

\* Calculated from the files removed and added. The other totals are the files scanned by ANALYZE, except 96 for the first build, which is from the query profile.

| Index | Index files / table files | Index size / table size | In the plan |
|---|---:|---:|---|
| Order comments, SUBSTRING, before clustering | 96 / 256 | 0.69 | yes |
| Order comments, SUBSTRING, after clustering | 291 / 256 | 0.69 | no |
| Order comments, WORD | 41 / 256 | 0.10 | yes |
| Mixed logs, SUBSTRING | 328 / 64 | 2.39 | no |
| Mixed logs, WORD | 67 / 64 | 1.01 | yes |
| Command lines, SUBSTRING | 52 / 64 | 1.50 | one of the patterns I tried |
| Command lines, WORD | 30 / 64 | 0.73 | yes |
| Windows events, SUBSTRING | 22 / 16 | 0.90 | yes |
| Windows events, WORD | 3 / 16 | 0.26 | yes |

"Yes" means that at least one search used the index. Mixed logs had 64 files when its indexes were clustered and analyzed. A later test added 10 rows in one more file.

- **Total size:** clustering changed the size of the Order comments SUBSTRING index by less than 0.04 percent in both builds, so size alone does not explain the change.
- **File size:** WORD on the same table and SUBSTRING on Windows events have files of about the same size and are still used.
- **More index files than table files:** this is also true for two indexes that are still used, so it is not enough to explain it.
- **Number of files:** the indexes with 96 files or fewer were used at least once and the two with 291 or more were not. That is too few cases to call it a limit.

The evidence points to something that affects this SUBSTRING index as a whole and not only the three searches I monitored. I have not established whether it is cost, the physical layout, an internal rule or something else.

Every checked query is in [results/eligibility.csv](results/eligibility.csv) and the file metrics are in [results/index_files.csv](results/index_files.csv).

### The same UUID, with the index and without it

```mermaid
flowchart TB
    Q["Search for one UUID<br/>1.5 billion rows"]
    subgraph I["With the index"]
        direction TB
        I1["Index files read<br/>96 of 96"] --> I2["Index rows scanned<br/>48,787,946"]
        I2 --> I3["Index rows returned<br/>3"] --> I4["Bitmap intersection"]
        I4 --> I5["Table files read<br/><b>1 of 256</b>"] --> I6["Table rows scanned<br/>4,987,518"]
        I6 --> I7["1 matching event<br/><b>0.92 s</b> median"]
    end
    subgraph S["Full scan"]
        direction TB
        S1["No index scan"] --> S2["Table files read<br/><b>256 of 256</b>"]
        S2 --> S3["Table rows scanned<br/>1,500,000,056"]
        S3 --> S4["1 matching event<br/><b>8.61 s</b> median"]
    end
    R["With the index<br/><b>99.61% fewer table files</b><br/><b>about 9.35x faster</b>"]
    Q --> I
    Q --> S
    I --> R
    S --> R
    classDef index fill:#1f6feb,stroke:#0b3d91,color:#ffffff
    classDef scan fill:#b35900,stroke:#7a3d00,color:#ffffff
    classDef result fill:#57606a,stroke:#32383f,color:#ffffff
    class I1,I2,I3,I4,I5,I6,I7 index
    class S1,S2,S3,S4 scan
    class Q,R result
    style I fill:none,stroke:#1f6feb
    style S fill:none,stroke:#b35900
```

Files and rows come from one profile for each side (11:58:35 and 12:22:04). Times are medians of compilation plus execution, 5 warm runs with the index (921 ms) and 14 without (8,612.5 ms, from 7.35 s to 11.53 s). They ran between 11:41 and 12:55 UTC, four of them before the new index was ready. The three runs from 06:35 in section 3 are not included. The 99.61% counts table files only. The search with the index also read all 96 index files. The profiles are in [PROFILES.md](PROFILES.md).

### Hypothesis: the first search and the cache

This is not tested. The same UUID search, with the same three n-grams and nearly identical selected file sizes, reported very different bytes read after the two builds. The first search on each new index was also different:

| Start (UTC) | Search | `read_bytes` | From cache |
|---|---|---:|---:|
| Dec 29, 18:19:50 | first search on the first index, a different text | 1,000,735,950 | 43% |
| Dec 29, 18:19:53 | the UUID | 658,017,478 | 100% |
| Dec 29, 18:20:45 | the UUID | 789,888,034 | 100% |
| Dec 30, 11:58:02 | first search on the second index, the UUID, 32 n-grams | 16,362,326,303 | 0% |
| Dec 30, 11:58:35 and four later runs | the UUID, 3 n-grams | 16,337,620,340 | 100% |

On December 29 the same search on the same index reported two values, so the number is not fixed for a query and an index. It may depend on what the first search put in the cache.

Four numbers that are easy to mix up:

| Number | What it is | UUID, Dec 29, 18:19:53 | UUID, Dec 30, 11:58:35 |
|---|---|---:|---:|
| `read_bytes` | whole query, from the query history | 658,017,478 | 16,337,620,340 |
| Cache hits and misses | one scan, from the profile (here the index scan) | 563.13 MB and 0 | 15.15 GB and 0 |
| `read_files_bytes` | full size of the selected files, index and table | 16,326,951,198 | 16,327,522,805 |
| Data decoded | not reported | unknown | unknown |

In the profiles, `read_bytes` equals the cache hits and misses of all scans, within rounding. It should not be read as the amount of data the query processed.
