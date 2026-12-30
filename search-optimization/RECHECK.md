# Is the SUBSTRING index used?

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

December 30, 06:35 UTC, median of three runs, compilation plus execution. Files come from the query history.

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
