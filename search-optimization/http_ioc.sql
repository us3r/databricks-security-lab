-- In which OCSF HTTP Activity field did this address appear? Each event counts once per field.
WITH found AS (
  SELECT time, explode(array_distinct(concat(
    array(named_struct('field', 'src_endpoint.ip', 'ip', src_endpoint.ip),
          named_struct('field', 'dst_endpoint.ip', 'ip', dst_endpoint.ip)),
    transform(coalesce(http_request.x_forwarded_for, array()),
      x -> named_struct('field', 'http_request.x_forwarded_for', 'ip', x)),
    transform(regexp_extract_all(
        coalesce(try_url_decode(http_request.url.path), http_request.url.path, ''),
        '\\b(\\d{1,3}(?:[.]\\d{1,3}){3})\\b', 1),
      x -> named_struct('field', 'http_request.url.path', 'ip', x)),
    transform(regexp_extract_all(
        coalesce(try_url_decode(http_request.url.query_string), http_request.url.query_string, ''),
        '\\b(\\d{1,3}(?:[.]\\d{1,3}){3})\\b', 1),
      x -> named_struct('field', 'http_request.url.query_string', 'ip', x))
  ))) AS s
  FROM http_activity)
SELECT s.field, count(*) AS event_count, min(time) AS first_seen, max(time) AS last_seen
FROM found
WHERE s.ip = '203.0.113.7'
GROUP BY s.field;
