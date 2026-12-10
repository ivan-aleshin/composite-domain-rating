# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Optional Telegram alerts for failed, stale, empty, or unlogged source updates
  and CrUX schema check failures, including the Actions run link.
- Experimental aggregate-only DDRI publication with temporal reputation,
  confidence, trend, structural-shock, candidate-score, and observed-risk
  fields.
- Post-refresh GitHub Actions workflow that builds DDRI from eight public
  consensus releases and attaches independent assets to weekly and latest data
  releases.
- Deterministic DDRI archive generation, input checksums, methodology metadata,
  release-history downloader, and unit tests.

### Changed
- Make DDRI resilient to one or two absent weekly releases by preserving an
  eight-week calendar grid with explicit missing observations.
- Anchor scheduled snapshot dates to the target UTC Sunday and validate every
  input filename, CSV snapshot date, release tag, and methodology version.
- Pin NumPy and pandas for reproducible DDRI output and share canonical rolling,
  trend, ranking, and scale-aware calculations with research scripts.

### Fixed
- Accept unknown risk counts in reconstructed consensus archives without
  dropping ranking observations or treating missing risk data as zero.
- Keep missing-source population checks advisory during weekly publication.
- Follow the migrated OpenPageRank download and authenticated URLhaus export,
  with secret redaction and shared abuse.ch key fallback.
- Match release source lineage to the exported snapshot date during backfills.

## [1.0.0-rc.1] - 2026-08-15

### Added
- Multi-week release stability analyzer for public GitHub data release assets.
- Release stability report for `data-2026-W23` through `data-2026-W32`,
  covering schema stability, source freshness, public-domain churn, top-N
  retention, and score drift.
- v1 release-readiness report with public stability, dbt build, source
  correlation, jackknife influence, and GitHub Actions health checks.

### Changed
- Promote the project status from beta to release candidate while keeping the
  scoring methodology version at `v0.3.0-beta`.
- Document successful scheduled `Weekly Data Refresh` runs as the production
  validation basis for this release track.
- Refresh README and methodology language for the v1 release-candidate scope.

## [0.2.0-beta] - 2026-06-06

### Added
- Public release diagnostics CLI and `docs/analysis/` reports generated from
  published release assets.
- Repository keepalive workflow with a two-week scheduled heartbeat.
- Risk-layer diagnostic analyses for source overlap, mart coverage, and
  shared-platform interpretation candidates.
- PhishTank downloader, BigQuery load configuration, staging model, and risk
  aggregation integration as the third risk-layer source.
- ThreatFox bulk export downloader, BigQuery load configuration, staging model,
  and risk aggregation integration as the second risk-layer source.
- Risk aggregation model and mart risk-field integration for URLhaus
  observations without changing consensus scoring.
- Weekly refresh steps for URLhaus risk-source download/load, separate from the
  ranking-source health gate.
- URLhaus downloader, BigQuery load configuration, raw source metadata, and
  staging model as the first beta risk-layer source.
- OpenPageRank bulk CSV ingestion, BigQuery loading, staging/intermediate
  models, mart integration, and tests as the fifth ranking source.
- Stable `data-latest` release asset support for automated consumers that need
  a persistent URL for the newest derived archive.
- CrUX public BigQuery schema smoke check for the weekly refresh workflow.
- Beta methodology documentation.
- Data license notes for current ranking sources and derived archive output.
- Source diagnostic dbt analyses for coverage, overlap, correlation, sparse-row breakdown,
  source agreement, disagreement outliers, and jackknife influence.
- OpenPageRank coverage, overlap, correlation, sparse-row breakdown, agreement,
  disagreement outlier, and jackknife diagnostic analyses.
- Five-source diagnostic methodology summary based on the `2026-05-18`
  development mart.
- CrUX public BigQuery source integration with staging, percentile scoring,
  mart integration, tests, diagnostics, and documentation updates.
- Public archive inclusion diagnostics and export filtering to exclude
  one-source-only rows while keeping them in the internal mart.
- Methodology version corrected to `v0.2.0-beta` for the CrUX scoring change;
  previous beta archives used the premature default `v1.0.0` label.
- Methodology version bumped to `v0.3.0-beta` for OpenPageRank scoring.

### Changed
- Keep `last_threat_seen` internal to the mart while omitting it from the
  public CSV risk-layer schema.
- Update the five-source methodology diagnostics summary using the published
  `2026-05-24` weekly mart.
- Scope weekly source freshness to the ranking raw tables loaded by the main
  workflow and update GitHub-provided actions to Node 24 versions.
- Simplify README local source refresh instructions around `--all`, a load
  loop, and the current five-source beta workflow.
- Sort public CSV archives by consensus score, source coverage, and domain for
  deterministic ranking output.
- Align the weekly refresh source-health gate with graceful degradation policy:
  one missing or empty loaded source warns, while two or more fail the run.
- Increase stale fallback TTLs for ranking sources and set future safety/risk
  feed TTLs to 15 days.
- Made GitHub data release publication rerun-friendly by updating existing
  prereleases and replacing assets when a data tag already exists.
- Synchronized source-scope documentation around OpenPageRank as the fifth
  ranking source and documented out-of-scope alternatives.
- Clarified code/data licensing language for derived archives.

## [0.1.0-beta] - 2026-05-16

### Added
- Initial repository scaffold (Sprint 0)
- Public roadmap.
- Tranco downloader, BigQuery raw loader, initial dbt mart, and score-direction test.
- Majestic Million downloader, BigQuery raw loader, staging/intermediate models, and mart integration.
- Source registry refactor for ingestion/load scripts and a mart `sources_count` invariant test.
- Cloudflare Radar bucket downloader, BigQuery raw loader config, staging/intermediate models, and mart integration.
- Beta scoring semantics requiring the configured minimum source coverage before emitting `consensus_score`.
- Mart validation tests for score range, coverage consistency, source population, and percentile population.
- Run-level mart `snapshot_date` semantics for coherent weekly archive snapshots.
- Release archive exporter for derived CSV and lineage JSON artifacts.
- Mart validation test requiring a single archive snapshot date per build.
- Weekly refresh workflow for source ingestion, dbt build/test, archive export, and data prerelease publishing.
