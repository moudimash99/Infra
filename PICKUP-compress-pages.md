# Compressed answers and cache headers (branch claude/compress-pages)

Only `nginx/conf.d/site.conf` changes. Not tried on a running nginx: read through only.

**Apply** (after merging; on the server, in `~/Infra`): `git pull --ff-only`, then `docker exec nginx nginx -t`, and only if
that says ok, `docker exec nginx nginx -s reload`. A file with a mistake is refused and the old one keeps running,
but a later restart of the container would fail on it: never leave a failed `nginx -t`.

**Check**, on the server (port 8080 is the outer nginx):
- `curl -s -D- -o /dev/null -H 'Host: unmatched.machaka.net' -H 'Accept-Encoding: gzip' http://localhost:8080/` shows `Content-Encoding: gzip`.
- Same with a `/static/css/style.css?v=...` address taken from the page: `max-age=31536000, immutable`. A fighter picture: `max-age=86400`.
- `-H 'Host: spirit.machaka.net'`, `/`: `max-age=60, s-maxage=300`. `/healthz` unchanged.
- Open a draft room in two browsers: picks still show up within seconds.

**Spirit Island still comes from home on every visit** until a Cloudflare Cache Rule is added (dashboard): when
hostname is spirit.machaka.net and path is `/`: eligible for cache, Edge TTL "use cache-control header", Browser TTL
"respect origin". Without the last setting the zone's 4 hours can replace the 1 minute, and a new page is seen hours late.
Check: a second GET shows `cf-cache-status: HIT`. After a publish, "Purge by URL" shows it at once.

**Go back:** revert the commit, `git pull`, `nginx -t`, reload. For the Cloudflare rule: switch it off and purge.
