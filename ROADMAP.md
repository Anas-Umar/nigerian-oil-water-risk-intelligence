
### 6. `ROADMAP.md`

```markdown
# NOWRI Roadmap

The goal: a transparent, reproducible **screening** workflow that flags where
oil-and-gas infrastructure meets mapped river networks in the Niger Delta, so
investigators know where to look. Proximity ≠ proof; this is by design.

## v0.2.0 — Portability & speed  (in progress)
- [ ] Docker image + Makefile targets
- [ ] GitHub Actions CI (multi-version Python)
- [ ] Replace O(n×m) distance calc with `shapely.STRtree` spatial index
- [ ] Resume-capable downloads with checksum verification for all sources
- [ ] Standalone HTML web map (`nowri.webmap`)

## v0.3.0 — Coverage & ground truth
- [ ] Extend to all nine Niger Delta states
- [ ] Integrate NOSDRA spill records for validation
- [ ] Geodesic distance option (`pyproj.Geod`) alongside planar AEQD

## v0.4.0 — Hydrology
- [ ] Flow-direction / connectivity analysis via DEM
- [ ] Upstream-downstream propagation of intersection flags

## v1.0.0 — Public release
- [ ] Peer-reviewed methodological note
- [ ] FastAPI screening endpoint
- [ ] Versioned data snapshots with DOI

## Explicitly out of scope
- Contamination measurement or risk scoring
- Attribution of specific spills to specific operators
- Real-time monitoring (batch screening only)
