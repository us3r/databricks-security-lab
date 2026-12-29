"""Synthetic security logs with planted needles, and the searches to run on them.

Everything here is pure text generation, so the SQL can be tested without Databricks.
All IPs come from documentation, benchmark or private ranges.
"""
from dataclasses import dataclass

IOC_IP = "203.0.113.7"          # 10 rows, scattered over the whole period
NEAR_MISS = "203.0.113.7"       # prefix of 203.0.113.70-79: 1000 rows that are NOT the IOC
BURST_IP = "203.0.113.200"      # 50 consecutive rows, log_source = 'restricted'
FRESH_IP = "203.0.113.250"      # only added by the freshness test
ABSENT_IP = "203.0.113.251"     # never present
IOC_HASH = "deadbeef" * 8       # 5 rows
DAYS = 30
START = "2026-11-01 00:00:00"


def check_rows(n: int) -> None:
    # Multiples of 1M keep the planted residues below from colliding.
    if n < 1_000_000 or n % 1_000_000:
        raise ValueError("--rows must be a multiple of 1000000")


def _r(salt: int, k: int) -> str:
    return f"pmod(xxhash64(id, {salt}), {k})"


def generator_sql(n: int) -> str:
    """SELECT that produces n rows. Deterministic: same n, same data."""
    check_rows(n)
    burst = n // 2 + 100
    src = f"concat('10.', {_r(1,256)}, '.', {_r(2,256)}, '.', {_r(3,254)} + 1)"
    dst = f"concat('198.18.', {_r(4,256)}, '.', {_r(5,254)} + 1)"
    user = f"concat('user', {_r(6,5000)})"
    host = f"concat('host-', {_r(7,20000)})"
    return f"""
SELECT
  id,
  timestamp_micros(unix_micros(TIMESTAMP'{START}') + id * {DAYS * 86400 * 1_000_000 // n}) AS event_time,
  CASE WHEN id BETWEEN {burst} AND {burst + 49} THEN 'restricted'
       ELSE element_at(array('firewall','proxy','sshd','windows','edr'), CAST(pmod(id, 5) + 1 AS INT)) END AS log_source,
  CASE
    WHEN pmod(id, {n // 10}) = 17 THEN concat('action=allow proto=tcp src=', {src}, ' dst={IOC_IP}:443 bytes=', {_r(8,900000)})
    WHEN pmod(id, {n // 1000}) = 23 THEN concat('action=allow proto=tcp src=', {src}, ' dst={NEAR_MISS}', pmod(id DIV {n // 1000}, 10), ':443 bytes=', {_r(8,900000)})
    WHEN id BETWEEN {burst} AND {burst + 49} THEN concat('action=allow proto=tcp src=', {src}, ' dst={BURST_IP}:8443 bytes=', {_r(8,900000)})
    WHEN pmod(id, {n // 5}) = 31 THEN concat('{{"event":"file_create","host":"', {host}, '","sha256":"{IOC_HASH}"}}')
    WHEN pmod(id, {n // 100}) = 41 THEN concat('{{"event":"process","host":"', {host}, '","cmd":"',
         CASE WHEN pmod(id DIV {n // 100}, 2) = 0 THEN 'PowerShell.exe -EncodedCommand' ELSE 'powershell.exe -encodedcommand' END, ' SQBFAFgA"}}')
    WHEN pmod(id, 5) = 0 THEN concat('action=', CASE WHEN {_r(9,3)} = 0 THEN 'deny' ELSE 'allow' END, ' proto=tcp src=', {src}, ' dst=', {dst}, ':', {_r(10,65535)} + 1, ' bytes=', {_r(8,900000)})
    WHEN pmod(id, 5) = 1 THEN concat({user}, ' ', {src}, ' GET https://site', {_r(11,100000)}, '.example/', sha2(CAST(id AS STRING), 256), ' status=200')
    WHEN pmod(id, 5) = 2 THEN concat('sshd[', {_r(12,32768)}, ']: Accepted publickey for ', {user}, ' from ', {src}, ' port ', {_r(10,65535)} + 1)
    WHEN pmod(id, 5) = 3 THEN concat('EventID=', element_at(array('4624','4688','4672','4625'), CAST(CASE WHEN {_r(13,50)} = 0 THEN 4 ELSE {_r(14,3)} + 1 END AS INT)), ' Computer=', {host}, ' Account=', {user}, ' Source=', {src})
    ELSE concat('{{"event":"process","host":"', {host}, '","user":"', {user}, '","sha256":"', sha2(concat('p', id), 256), '"}}')
  END AS message
FROM range({n})""".strip()


@dataclass(frozen=True)
class Case:
    name: str
    question: str           # what the case answers in the article
    predicate: str
    expected: int | None    # None: only check that both tables agree


def cases(n: int) -> list[Case]:
    check_rows(n)
    regex_ip = IOC_IP.replace(".", "[.]")
    ioc_list = [IOC_IP, BURST_IP] + [f"192.0.2.{i}" for i in range(1, 49)]
    ors = " OR ".join(f"search_word(message, '{ip}')" for ip in ioc_list)
    last_week = f"event_time >= timestampadd(DAY, {DAYS - 7}, TIMESTAMP'{START}')"
    return [
        Case("ip_substring", "Fast, but does it also match .70-.79?", f"search_substring(message, '{IOC_IP}')", 1010),
        Case("ip_word", "Is WORD exact for an IP?", f"search_word(message, '{IOC_IP}')", 10),
        Case("ip_search_ip", "Exact, but is search_ip (Beta) accelerated?", f"search_ip(message, '{IOC_IP}')", 10),
        Case("ip_substring_and_search_ip", "Accelerated prefilter plus exact check", f"search_substring(message, '{IOC_IP}') AND search_ip(message, '{IOC_IP}')", 10),
        Case("ip_like", "Existing LIKE rules, unchanged", f"message LIKE '%{IOC_IP}%'", 1010),
        Case("ip_rlike", "Existing regex rules", f"message RLIKE '(^|[^0-9.]){regex_ip}([^0-9.]|$)'", 10),
        Case("ip_cidr", "CIDR hunt", "search_ip(message, '203.0.113.0/25')", 1010),
        Case("ip_burst", "All hits in one short window", f"search_word(message, '{BURST_IP}')", 50),
        Case("ip_absent", "IOC that is not there (the usual answer)", f"search_word(message, '{ABSENT_IP}')", 0),
        Case("ip_last_week", "Same IOC, last 7 days only", f"{last_week} AND search_word(message, '{IOC_IP}')", 2),
        Case("hash_substring", "File hash", f"search_substring(message, '{IOC_HASH}')", 5),
        Case("cmd_insensitive", "Case-insensitive command line", "search_substring(message, 'powershell.exe -encodedcommand', case => 'insensitive')", 100),
        Case("short_substring", "4 characters: below the SUBSTRING minimum", "search_substring(message, '4625')", None),
        Case("short_word", "Same event ID with WORD", "search_word(message, '4625')", None),
        Case("common_term", "Term present in every file", "search_substring(message, 'action=deny')", None),
        Case("ioc_list_50_or", "50 IOCs as constants", f"({ors})", 60),
    ]


def case_sql(table: str, case: Case) -> str:
    # max(length) forces the query to read matching values, not just count them.
    return f"SELECT count(*) AS hits, max(length(message)) AS max_len FROM {table} WHERE {case.predicate}"


def ioc_join_sql(table: str, ioc_table: str) -> str:
    # The pattern is a column, not a constant, so the docs imply no acceleration.
    return (f"SELECT count(*) AS hits, max(length(l.message)) AS max_len FROM {table} l "
            f"JOIN {ioc_table} i ON contains(l.message, i.ioc)")
