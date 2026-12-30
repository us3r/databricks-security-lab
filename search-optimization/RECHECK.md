# Is the SUBSTRING index used?

I built the SUBSTRING index twice on the same 1.5-billion-row TPC-H order comments table. Both times the index appeared in the plan for a UUID search and later disappeared.

On December 30 the execution profiles showed three strategies for the same UUID. The first index scan filtered on 32 n-grams, the next on three. The later run read all 256 table files without an index scan.

With a warm cache the median was 0.92 s across five runs with the index and 8.61 s across 14 full scans, all between 11:41 and 12:55 UTC that day. After the change, none of 219 sampled SUBSTRING plans used the index. All 73 WORD control plans still used theirs.

I do not know what triggered either change.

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
