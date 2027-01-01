## v3.10.0 (Comprehensive Health Tab — 50 Upgrades Across Backend, Charts, UX, AI & Integrity — 2027-01-01)
- **Health Backend, Sync & Integrations (`#1`–`#10`, Migration `2027-01-01-v14`):**
  - Added 5 biometric columns (`spo2_avg`, `hrv_ms`, `stress_avg`, `vo2max`, `nap_minutes`) on `health_metrics` and 2 indexes (`idx_health_metrics_updated`, `idx_health_workouts_source_date`), preserving main night sleep against short naps.
  - Added `GET/PUT /api/health/goals` (workout-adjusted `dynamic_water_goal_ml` & `dynamic_calorie_goal`), atomic `add_water_ml`, `PUT /api/health-metrics/{date}`, `GET /api/health/body-composition?days=90`, workout filtering/pagination/`by_sport_30d`/`weekly_load` + `POST`/`DELETE /api/health/workouts`, Strava incremental `after` cursor + 5 HR zones + `compress_json_blob()` streams, 120s webhook idempotency dedup, formula-safe `GET /api/health/export?format=csv&days=365`, and `GET /api/health/workouts/{strava_id}/gpx`.
- **Health Frontend Charts & Interactions (`#11`–`#20`):**
  - Added Chart.js click-to-select-day, `vs prev W/M` delta pills, `.health-quicklog-bar` (`+250ml`/`+500ml`/`+Weight`) with optimistic UI + 5s Undo, HR Zones Z1–Z5 stacked bar, synced Leaflet hover marker on workout stream charts, Sport Type filter chips, keyboard navigation (`ArrowLeft`/`ArrowRight`/`t`), `Edit Day` modal, Export CSV button, `_healthLoadSeq` race guard, and touch-scrubbing Sleep Hypnogram SVG.
- **Health Visual Design, Dark Mode, Mobile & Accessibility (`#21`–`#30`):**
  - Built cohesive `.health-*` CSS system with `:focus-visible` rings, 76×76 SVG `.health-readiness-ring`, 4-segment `.health-sleep-stage-bar`, `.health-rings-strip`, Warm Obsidian Dark Mode harmonization, 36–38px mobile touch targets & scrollable period pills, `.health-skeleton-card`/`.health-empty-state`, `.health-hr-zone-1..5`, `.health-ai-insight-pill`/`.health-doctor-card`, and print-optimized Health layout.
- **Health AI Coaching, Sleep/Anomaly Intelligence & Telegram (`#31`–`#40`):**
  - Added `GET /api/health/readiness` (0–100 `Peak`/`Moderate`/`Recovery`), `sleep_debt_7d_min`/`bedtime_std_min`/`circadian_score`, `illness_or_overtraining_risk`, upgraded AI Doctor review & `GET /api/health/workouts/{strava_id}/coaching`, multi-screen Health OCR (`sleep_stages`, `weight_kg`, `workout_preview`), interactive `/health` Telegram inline buttons (`+250ml`/`+500ml`/`Sleep Coach`/`AI Doctor`), cross-domain Health ↔ Journal/Todo correlations, and personalized bedtime reminders.
- **Health Data Integrity, Performance & Test Suite (`#41`–`#50`):**
  - Extended `import_sync_data` for `weight_kg` + 5 biometric columns, added `health_workouts` LWW guard & `health_workouts_blobs` pruning, added `health_anomalies` check in `run_daily_data_integrity_audit`, trimmed `get_bootstrap_overview` to 12 lightweight KPI columns, filtered `health_stale` to wearable metrics only, wired `lh:health-mutated` live Overview refresh, projected workouts into Calendar, preserved Habit Freeze streaks on auto-tick, and added `tests/test_health_pipeline.py`.

## v3.9.0 (Unified Calendar & Productivity Hub — 50 Comprehensive Upgrades — 2027-01-01)
- **Calendar Backend, Schema & Sync (`#1`–`#10`, Migration `2027-01-01-v13`):**
  - Added 11 new `calendar_events` columns (`end_date`, `rrule`, `recurrence_until`, `exdates`, `color`, `reminders_json`, `attendees_json`, `meeting_url`, `timezone`, `deleted_at`, `series_id`) and 3 `todos` columns (`start_time`, `duration_min`, `calendar_event_id`).
  - Added RRULE (`DAILY`/`WEEKLY`/`MONTHLY`/`YEARLY`) & multi-day expansion, `GET /api/calendar/range` (with commute `travel_buffers`), `GET /api/calendar/year-density`, `GET /api/calendar/free-slots`, time-overlap `conflicts` detection, `GET /api/calendar/export.ics` & `POST /api/calendar/import.ics` (RFC 5545), soft-delete + `POST /api/calendar/events/{id}/restore`, `GET /api/calendar/search`, `PATCH /api/calendar/events/{id}/move`, `POST /api/calendar/events/batch-move`, HUST timetable projection + `PUT /api/hust/exams/{id}`, and subscription renewal projection.
- **XCalendar Core Views & Interactions (`#11`–`#20`):**
  - Added drag-to-reschedule & edge-resize on Day/Week time grids, click-and-drag slot creation, multi-day spanning bars, live "Now" indicator line with auto-scroll, keyboard shortcuts (`J/K/T/D/W/M/Y/S/C`), undo toast on move/delete, Year view density heatmap & popover, mini-calendar active-week highlight, and collapsible mobile mini-calendar sidebar toggle.
- **Unified Tasks & Habits ↔ Calendar Integration (`#21`–`#30`):**
  - Added `POST /api/todos/{id}/timeblock` (drag-and-drop task time-blocking onto Calendar), `POST /api/todos/bulk` (`complete`/`reschedule`/`delete`), `subtask_count`/`subtask_done_count` + `overdue`/`upcoming`/`in_progress` filters, `weekdays`/`custom` recurrence, Habit Freeze/Rest (`status=2`) preserving streaks + weekly progress, in-calendar habit check-in strip, and one-click Pomodoro start from events/tasks.
- **Calendar Visual Design, Dark Mode, Mobile & Accessibility (`#31`–`#40`):**
  - Made `#xcalFixedSidebar` collapsible under `1024px`, lifted mobile `#calEventPopover` above `#mobileBottomNav`, added `:focus-visible` rings across all Calendar controls, unified Dark Mode to warm Obsidian tokens (`rgba(244,245,243,0.11)` gridlines), added Apple Calendar left accent bars + `.is-past` dimming, capped `.xcal-allday-sticky`, added responsive Month rows + 38px mobile touch targets, smooth 160ms view transitions, and print-friendly Calendar layout.
- **AI Smart Scheduling & Proactive Calendar Intelligence (`#41`–`#50`):**
  - Added `POST /api/calendar/quick-add` (Vietnamese NL quick-add), `POST /api/calendar/auto-timeblock` (`plan_task_time_blocks`), `POST /api/calendar/study-plan`, `POST /api/calendar/import-schedule`, `POST /api/calendar/events/{id}/reflect` (`record_event_reflection`), commute-aware travel buffers & rain alerts in calendar reminders, and series-aware Google Calendar sync.

## v3.8.0 (Round 2 Deep System Audit — 100 Additional Improvements `#101`–`#200` — 2026-12-29)
- **Domain 1 — Core Backend, DB/Turso, Sync & Security (`#101`–`#120`):**
  - Replaced missing `fitz` with `pypdf.PdfReader` in Web AI PDF chat (`#101`), returned `404` on missing habit in `toggle_habit_log` (`#102`), fixed `categorize_pending` fallback to `'Other'` (`#104`), allowed `'in_progress'` in `update_todo` (`#105`), added `_csv_safe_cell()` CSV formula-injection guard (`#107`), capped `decompress_json_blob()` against zip bombs (`#112`), and hardened Turso/sync/auth edge cases.
- **Domain 2 — API Routers & Domain Validation (`#121`–`#140`):**
  - Cleared `deleted_records` tombstones on `save_journal` (`#122`), masked secrets in `/api/health-metrics/setup` (`#124`), enforced `end_time > start_time` (`400`) on calendar events (`#134`), validated HUST course weight sum `== 100` (`400`) (`#137`), and hardened location, commute, subscriptions, strava, and planner routers.
- **Domain 3 — AI Assistant, Telegram Bot & Parsers (`#141`–`#160`):**
  - Added `_wrap_untrusted()` prompt-injection fencing (`#141`), fixed ISO week-year calculation across year boundaries (`2026-12-31` -> `isocalendar()`) (`#143`), hardened `parse_vietnamese_amount()` against trailing bank notes like `"50,000 VND - ATM"` (`#146`), guarded `is_place_search_query()` against past-tense queries (`#159`), and hardened parsers & briefings.
- **Domain 4 — Frontend JS, Timezone & PWA State (`#161`–`#180`):**
  - Eliminated `new Date().toISOString()` UTC date drift in `life_hub.js` (`#161`) and unified local VN date formatting, hardened modal/drawer focus & state cleanup, improved offline sync retry/backoff, and fixed edge-case rendering across `app.js`, `calendar_budgets.js`, `health_sync.js`, `english_tracker.js`, `hust_academic.js`, and `location_tracker.js`.
- **Domain 5 — CSS/UX, Print/Dark Mode, Docker, CI & QA (`#181`–`#200`):**
  - Added `color-scheme: light/dark` on `:root`/`html.dark`, removed 7 dead `#ID` selectors & 4 obsolete `-webkit-overflow-scrolling` rules, hardened `@media print` (hiding modals/overlays/FAB + `print-color-adjust: exact`), fixed `.bui-cal-popover` width (`min(302px, calc(100vw - 24px))`), and added `scrollbar-gutter: stable` on `#mainScrollArea`.
  - Slimmed `Dockerfile` (removed `curl` apt layer, switched `HEALTHCHECK` to Python `urllib.request`, added `PYTHONUNBUFFERED=1`, `PYTHONDONTWRITEBYTECODE=1`, `--limit-concurrency 64`), added `.github/dependabot.yml`, `pyproject.toml` (`ruff`), `workflow_dispatch` + `pip-audit` in `ci.yml`, manifest/static/duplicate-ID checks in `scripts/check_assets.py`, updated `README.md` & `AGENTS.md`, added boundary security tests (`413`, expired cookie, `Referer` CSRF, concurrent WAL), eliminated live HTTP calls in sync trigger tests, and expanded `e2e_playwright_smoke.py`.

## v3.7.1 (Post-Release Verification Hotfixes — 2026-12-27)
- **AI Streaming Budget & Circuit-Breaker Parity (`app/ai/llm_client.py`):** Aligned streaming LLM calls with the same token-budget and circuit-breaker checks used by non-streaming calls.
- **Dark-OS Light Mode & Frontend JS Guards (`static/index.html`, `static/js/calendar_budgets.js`, `static/js/app.js`, `static/js/offline_sync.js`):**
  - Fixed Light Mode theme persistence on Dark-OS devices by explicitly setting `.light` / `data-theme="light"` so the `@media (prefers-color-scheme: dark)` CSS fallback never overrides a user's chosen Light Mode.
  - Added `_calCssEsc` for safe CSS selector escaping in calendar interactions, handled `URL` objects cleanly in the global `fetch` `401` interceptor, and prevented duplicate `checkPinAuth` triggers in `offline_sync.js`.

## v3.7.0 (Comprehensive 100-Point Full-Stack System Audit Remediation — 2026-12-27)
- **Domain 1 — Core Backend, DB/Turso, Sync, Maintenance & Security (`#1`–`#20`):**
  - Synced `CURRENT_SCHEMA_VERSION` with `MIGRATIONS[-1][0]` (`2026-12-26-v12`) so composite `(ref_no, type, amount)` index migration always applies on existing DBs; updated `import_sync_data()` to key `tx_by_ref` by composite `(ref_no, type, amount)`, preserve `todo_subtasks`, `receipt_url`, and `english_vocab.sm2_*`, and respect `updated_at` LWW on HUST/rules tables.
  - Fixed `import_extra_sync_tables()` return count and delta `commute_samples` natural-key resolution; fixed `_parse_iso_dt()` in `app/maintenance.py` to parse legacy `"%H:%M - %d/%m/%Y"` `sepay_last_sync` values; added retention pruning for unbounded log tables, streaming chunked upload cap in `upload_statement`, SQLite WAL/cache PRAGMAs, and WebSocket connection limits.
- **Domain 2 — API Routers & Domain Logic (`#21`–`#40`):**
  - Added missing `import asyncio` in `app/routers/budgets.py`; hardened `app/routers/mifitness_import.py` with DNS-resolved SSRF blocking, 5 MB streaming GPX cap, and `<!DOCTYPE`/`<!ENTITY` XXE rejection; enforced strict magic-byte validation in `_detect_receipt_mime()` (`app/routers/finance_accounts.py`).
  - Synced exam deletion with `calendar_events` in `app/routers/hust_academic.py`, hardened backup/calendar/commute/health/location/journal/subscriptions routers against invalid inputs, race conditions, and cache staleness.
- **Domain 3 — AI Assistant, Telegram Bot & Parsers (`#41`–`#60`):**
  - Fixed missing `Tuple` import in `app/ai/scholarship_179.py`; replaced missing `fitz` PDF reader in `app/ai/telegram_bot.py` with `pypdf.PdfReader`; normalized all 8 action aliases (`add_expense`/`add_income`/`add_transfer`, `check_habit`, `update_health_metrics`, `add/update/delete_hust_exam`) in `app/ai/telegram_actions.py`.
  - Fixed `query_finance_comparison` parameter alignment, `learn_category_rule` DB connection forwarding, `/audit` bank balance key, `settledebt:` (`settled`), `renewsub:` (`Bills & Utilities`), and hardened parsers/LLM routing/prompt guardrails.
- **Domain 4 — Frontend JS, Offline Sync, Realtime & XSS/State Hygiene (`#61`–`#80`):**
  - Removed undeclared `badge`/`icon` in `static/js/realtime_sync.js`; hardened `checkPinAuth()` in `static/js/app.js` to fail-closed when `lh_pin_enabled === '1'`; added `_journalLoadSeq` race guard & auto-save flush on date switch in `static/js/life_hub.js`.
  - Escaped `'` and `\` in `_calEsc`/`escHust` and migrated interpolated `onclick` handlers to `dataset` attributes (`calendar_budgets.js`, `hust_academic.js`); preserved queued offline mutations on `401`/`408`/`429` and fixed first-visit SW update listeners (`offline_sync.js`); removed duplicate `selectEl.onchange()` dispatch.
- **Domain 5 — CSS/UX, Dark Mode/Mobile, Testing, CI/CD & Ops Scripts (`#81`–`#100`):**
  - Replaced deprecated `update/` mirror script in `push_github.py` with safe root-repo pre-push gate wrapper; hardened `gdrive_apps_script.gs` & `gworkspace_apps_script.gs` to fail-closed via `PropertiesService.getScriptProperties()`; fixed stale `#headerCmdTrigger` in `tests/e2e_playwright_smoke.py` (`Control+k`) + `--strict` flag.
  - Hardened `Dockerfile` (`exec uvicorn ... --proxy-headers --timeout-graceful-shutdown 15`, read-only `/app`), `.dockerignore`, `.github/workflows/ci.yml` & `keep-alive.yml`, `requirements-dev.txt`, `scripts/check_assets.py` (CSS `<11px` check), and `tests/evals/golden_assistant_eval.py` (dynamic dates + per-case SQLite snapshot isolation).
  - Upgraded Light Mode contrast tokens to WCAG AA (≥4.5:1), mapped missing Dark Mode hex classes + `prefers-color-scheme: dark` fallback, enlarged mobile header touch targets (`40px`) + `dvh` fallbacks, restored `var(--ring)` focus rings, standardized `--z-*` layer tokens, replaced `transition: all`, and added `prefers-reduced-transparency` fallback.

## v3.6.0 (Full 30-Point System Audit Remediation — 2026-12-26)
- **Group 1 — Financial Logic & Data Integrity (`#1`–`#6`):**
  - Replaced single-column `idx_trans_ref_no_unique` with composite `UNIQUE` index `idx_trans_ref_type_amount_unique(ref_no, type, amount)` in `app/database.py`, `app/migrations/runner.py` (`2026-12-26-v12`), and live Turso so MB Bank `5,500 ₫` international JCB card fees sharing `FT...` `ref_no` never get dropped.
  - Hardened `_extract_rule_pattern()` and `learn_category_rule()` in `app/ai/categorizer.py` to strip bank/transfer/card tokens and block personal-name patterns (cleaned poisoned live Turso rules `#5`, `#7`, `#8`, `#9` without touching transactions).
  - Enforced `is_category_compatible(trans_type, category)` across `category_rules`, `user_rules`, heuristics, and LLM outputs.
  - Added `detect_self_transfer_candidates()` and `detect_debt_repayment_matches()` in `app/core/data_audit.py` + post-SePay Telegram inline prompts and callbacks (`marktransfer:`, `dismisstransfer:`, `settledebt:`, `dismissdebt:`).
  - Upgraded health sleep merge guard in `app/routers/health.py` so complete `>=120m` sleep records (or longer updates over `<120m` fragments) supersede early short fragments while still blocking naps from overwriting real night sleep.
- **Group 2 — Performance, Render 512 MB RAM & Sync (`#7`–`#12`):**
  - Added bounded SQL filtering (`location_days=30, max_location_rows=5000`) to `export_sync_data()` via `_export_gist_backup_data()` for Gist cold backups while preserving full `/api/sync/export-data` behavior.
  - Added `app/core/bounded_state.py` (`bounded_set`, `prune_bounded_dict`, `bounded_append_list`) and bounded `_PENDING_*`, `_CHAT_HISTORY`, `_SPEAK_MODE`, `_LAST_ROUTE_TOKEN_BY_CHAT`, and `_BUS_STOPS_CACHE` (`_MAX_PENDING_MEM = 64`).
  - Offloaded all remaining direct `get_db_connection()` calls inside `async def` functions (`categorizer.py`, `telegram_bot.py`, `budgets.py`) to `asyncio.to_thread()` (0 hits in AST scan).
  - Added 15-minute SePay catch-up sync, daytime 28h sensor staleness Telegram alerts (`check_and_send_sync_staleness_alert()`), and 12-hour `compact_old_location_points(retention_days=14)` compaction in `app/maintenance.py`.
- **Group 3 — PWA, Offline Queue & Frontend UX (`#13`–`#18`):**
  - Wired `window.offlineAwareFetch` into key mutating actions across `life_hub.js`, `app.js`, and `health_sync.js`.
  - Expanded `static/sw.js` (`lifehub-v3.6.0`) to precache all 16 JS modules with Stale-While-Revalidate caching, and added throttled `visibilitychange` `reg.update()` checks in `offline_sync.js`.
  - Added `dark:` pairs to 56 bare light template lines (`english_tracker.js`, `hust_academic.js`, `life_hub.js`, `app.js`, `system_health.js`), upgraded all 53 sub-11px classes to `text-[11px]`, and unified mixed EN/VI controls in `ai_chat_drawer.js`.
- **Group 4 — Security & Reliability (`#19`–`#23`):**
  - Tightened `_CSP_HEADER` by removing dead external CDN origins while retaining local Tailwind Play CDN directives.
  - Added `[data-action]` event delegation in `shadcn_ui.js` and migrated primary sidebar, sync, and SW banner buttons in `static/index.html`.
  - Added same-origin `Origin`/`Referer` CSRF guard for cookie-authenticated mutating API requests in `pin_auth_middleware` and lowered `_MAX_PIN_TRACKED_IPS` to `512`.
  - Replaced 41 silent `except Exception: pass` blocks in `runner.py`, `database.py`, `health.py`, and `location.py` with debug/warning logging.
- **Group 5 — Architecture, Hygiene & Testing (`#24`–`#30`):**
  - Modularized bounded-state and data-audit helpers into `app/core/bounded_state.py` and `app/core/data_audit.py`.
  - Removed dead orphaned `getElementById()` references, trimmed 38 redundant `!important` declarations in `static/css/style.css` (`253 -> 215`), added CSS `<link rel="preload">`, created `scripts/check_assets.py`, and updated `.github/workflows/ci.yml`.
  - Replaced deprecated `asyncio.iscoroutinefunction` with `inspect.iscoroutinefunction` in `app/routers/english.py`.
  - Exposed `GET /api/system/data-integrity`, added the collapsible **Data Integrity Audit** panel in Settings (`system_health.js`), and scheduled daily 21:15 VN read-only Telegram audit alerts (`check_and_send_daily_data_audit()`).

## v3.5.3 (Sidebar Smooth Pop-Out Polish — 2026-12-25)
- Eliminated the leftward icon snap on sidebar click by removing the `translate3d(3px, 0, 0)` idle hover nudge that fought `:active` `scale(0.93)`.
- Slowed and unified both the circular pop-out button CSS transition (`0.56s cubic-bezier(0.22, 1, 0.36, 1)`) and `_renderSidebarWaveSvg()` concave notch wave (`560ms` quartic ease-out) so the active circle glides smoothly out from inside the capsule rail.

## v3.5.2 (Sidebar Wave Notch Alignment Fix — 2026-12-25)
- Restored exact `.sidebar-dock-stack` geometry (`width: 50px; margin: auto 0 auto 12px; padding: 40px 0;`) in `static/css/style.css` to match `_renderSidebarWaveSvg()` (`xL=12, xR=62, minCy=topY+58.33px`), fixing the Home (`#navTabDashboard`) concave notch misalignment where `padding: 10px 6px` clamped the notch 29px below the popped-out Home button.

## v3.5.1 (AI Debt Direction & Amount Lookup Fix — 2026-12-22)
- Clarified Vietnamese loan direction rules in `app/ai/telegram_bot.py` (`cho <ai> vay` / `nợ mình` → `owed_to_me`; `mình vay` / `mình nợ` → `i_owe`), stopped passing full sentences into transaction `search`, and instructed the assistant to re-answer typo corrections (`thấy*`) instead of replying `Done!`.
- Enhanced `query_transactions_tool()` in `app/ai/ai_tools.py` to match VND amounts and shorthand (`300k`, `300.000`, `1.2tr`) directly inside `search`.

## v3.5.0 (Video Feedback Polish — 2026-12-22)
- **Finance Breakdown & Cashflow Polish (`static/js/app.js`, `static/css/style.css`):**
  - Fixed `Breakdown` hover headline truncation (`"2. M"`) via `_formatBreakdownMoney()` and `_stabilizeCategoryMeterRoll()`, keeping `.ctx-num` crisp and unbroken during hover transitions.
  - Compacted `#financeCategoryMeter` and Finance Cashflow chart containers (`_syncCashflowContainerHeight()`, `#weeklyChartContainer`, `#monthlyChartContainer` `11rem`) so `Breakdown` + `Cashflow` balance beside `Budgets` + `Debts`, and replayed Finance KPI count-up animations whenever returning to `#section-finance`.
- **Routes & Health Polish (`static/js/location_tracker.js`, `static/js/health_sync.js`):**
  - Removed the external `router.project-osrm.org/match/v1/driving/` snap fetch from `renderRouteMap()` so routes draw clean direct GPS polylines with zero HTTP 400 errors or distorted loops.
  - Updated `loadHealthSummary()` to auto-select the latest date with real activity data (`steps > 0`) when today has no activity yet (labeling empty today as `<date> (No data yet)`).
- **Overview, Header, Habits & Journal Polish (`static/index.html`, `static/css/style.css`, `static/js/life_hub.js`):**
  - Matched `#headerThemeToggleBtn` sizing/border parity (`h-9 w-9 rounded-xl`) with `#aiChatToggleBtn`; removed redundant `Net Balance` / `Finance →` text on Overview, hid `#dashExamNextBadge` clutter, capped `#dashExamCountdownList` at `max-h-[210px] overflow-y-auto`, and balanced `#dashHealthOverviewCard` in the 2-column grid.
  - Restored the 53-week Habit Contributions Heatmap (`#habitContribCardMount`) inside unified `Calendar` -> `Habits` by fixing `#section-todos` visibility assumptions in `loadHabits()` / `renderHabitAreaChart()`.
  - Flattened `#section-journal` into 4 standalone hairline `apple-card` cards (`Date + Mood + Editor`, `Gratitude`, `Lessons`, `Journal History`) with sleek `4px` scrollbars.
- **Global Stagger Motion & Sliding Pills (`static/js/shadcn_ui.js`, `static/js/calendar_budgets.js`, `static/js/life_hub.js`, `static/css/style.css`):**
  - Added `window.replayTabStagger()` on tab and sub-tab switches, hardened `syncAllSlidingSegmentedIndicators()` via container-relative `getBoundingClientRect()`, and triggered `_scheduleCalSegmentedSync()` across all 5 Calendar views (`Day · Week · Month · Year · Schedule`) while keeping `#sidebarWaveSvg` untouched.

## v3.4.0 (Dashboard v14 Clean Bento — 2026-12-22)
- **Overview Bento Redesign (`static/index.html`, `static/css/style.css`, `static/js/life_hub.js`):**
  - Rebuilt `#section-dashboard` with the clean Dashboard v14 3-column upper bento grid: **Net Balance Hero Card** (with `+ Add Tx` / `Ask AI` pill CTAs and live **Monthly Spending** progress bar), **2×2 Compact KPI Matrix** (signature Sage Green gradient highlight tile for `Habits` + 3 clean neutral tiles for `Tasks`, `Mood`, `Speaking`), and **Cashflow Snapshot** rounded-top vertical bar chart (`Income` / `Expense` / `Net`).
  - Added Framer-Motion-feel CSS animations (`.v14-stagger` / `@keyframes v14FadeUp`, `.v14-bar` / `@keyframes v14BarGrow`, subtle `.v14-card-interactive` hover lift, full `prefers-reduced-motion: reduce` support).
- **One-Click Header Theme Toggle Wipe (`static/index.html`, `static/js/calendar_budgets.js`):**
  - Added `#headerThemeToggleBtn` beside `#aiChatToggleBtn` wired to `toggleWarmDarkMode(event)` with circular View Transitions wipe and live icon sync.
- **Preserved Contracts:** Kept `#sidebarWaveSvg` concave-notch wave, unified `Calendar` (`Tasks · Habits · Calendar`), Finance cleanup, and expanded Health cards completely intact.

## v3.3.1 (2026-12-21)
- **Restored Classic Concave-Notch Sidebar Wave (`#sidebarWaveSvg`):**
  - Restored `<svg id="sidebarWaveSvg">` and `#sidebarCapsulePath` (`capsuleSoftShadow`) in `static/index.html`, removed the rectangular frosted box around `#sidebarCapsuleInner` so the liquid curved notch connects cleanly to the popped-out circular active button.
  - Restored `.sidebar-wave-svg`, `.sidebar-capsule-svg-fill`, `.sidebar-rail-line-stroke`, and the white-on-white floating pop-out `.sidebar-dock-btn.sidebar-tab-active` (`translate3d(31px, 0, 0) scale(1.06)`, dark parity `#2B302D`) in `static/css/style.css`.
  - Updated `test_ui_apple_minimalist_v21060.py` and `test_ui_minimalism_v310.py` to match the restored wave contract.

## v3.3.0 (Video Feedback Wave 2 — Unified Calendar & Smooth Sliding Pills — 2026-12-21)
- **Unified `Tasks · Habits · Calendar` Section:**
  - Hidden the standalone Planner (`#navTabTodos`, `#mobileNav_todos`) navigation item so `Calendar` serves as the single unified entry while preserving `#todos` / `#habits` / `#calendar` hash routing and deep-links (`static/index.html`, `static/js/life_hub.js`).
  - Added an un-boxed `.apple-segmented.unified-cal-mode-bar` (`#unifiedCalModeBar`) top switcher (`Tasks · Habits · Calendar`) and `switchUnifiedCalSection()` smoothly toggling `#plannerTodosView`, `#plannerHabitsView`, and `#xcalShell` (`static/index.html`, `static/js/life_hub.js`, `static/css/style.css`).
- **Google Calendar Split Layout & 5 Views (`Day · Week · Month · Year · Schedule`):**
  - Added permanent desktop left mini-calendar & source filter pane (`#xcalFixedSidebar` with `#xcalFixedMiniGrid`, rounded-square `8px` active/today tiles, circular source dots, and `#xcalFixedSourceFilters`) beside `#xcalMainPane` (`static/index.html`, `static/css/style.css`, `static/js/calendar_budgets.js`).
  - Removed `4-Day` / `3 Day` (`three_day`) view options and the `#calCountsSummary` (`0 items` / `113 items`) toolbar badge; added `renderXCalYearView()` 12-month overview (`#unifiedCalendarYearGrid`), Google Calendar-style `renderXCalScheduleView()`, pinned sticky all-day strip (`.xcal-allday-sticky`, `.xcal-time-sticky-hdr`), and smooth `0.22s` view transitions (`static/js/calendar_budgets.js`, `static/css/style.css`).
- **Global Sliding Segmented Pill Indicator:**
  - Added `syncAllSlidingSegmentedIndicators()` (`MutationObserver` + `ResizeObserver` + theme/resize listeners) and `.apple-seg-indicator` styles across Light and Dark modes so all `.apple-segmented` controls glide smoothly behind the active tab (`static/js/shadcn_ui.js`, `static/css/style.css`).

## v3.2.0 (Video Feedback Wave 1 — 2026-12-21)
- **Sidebar & Navigation Polish:**
  - Restored the classic compact circular `#appSidebar` (`74px` rail, `38x38px` circle `.sidebar-dock-btn`) with smooth rightward floating pop-out (`translate3d(26px, 0, 0) scale(1.08)`) across Light and Dark modes and clean `14px` tab-switch spacing (`static/css/style.css`).
  - Removed `#headerCmdTrigger` (`Quick jump... Ctrl K`) from the top header while retaining the `Ctrl/Cmd+K` keyboard shortcut (`static/index.html`, `static/js/app.js`).
- **Finance Workspace Streamlining & Live Editing:**
  - Removed `#financeAccountsGoalsHost`, `#financeExportMenuWrap`, and `#txResetFiltersBtn`, moved `+ Add Tx` directly onto the filter bar, added a 520ms ease-out VND KPI count-up animation (`_animateFinanceKpiValue`), and added `AbortController` + `_txSeq` date-filter race protection in `loadTransactions()` (`static/index.html`, `static/js/app.js`).
  - Replaced the inspector receipt attach/preview row with inline editable `#txInspectorDescInput` backed by `PATCH /api/transactions/{tx_id}/description` (`static/js/app.js`, `app/main.py`).
- **Health, Location & Persistent Auth:**
  - Restored default-expanded Health cards (`_healthExpandedCards`), fixed `Week` period switching / double-render in `static/js/health_sync.js`, and formatted saved `Home` location label as `Home (Hà Nội)` in `static/js/location_tracker.js`.
  - Enabled persistent 365-day PIN session cookies (`PIN_COOKIE_MAX_AGE_SEC`, DB-persisted `app_session_secret`, `samesite="lax"`, `expires` + `max_age`), hardened Health sleep fragment-shrink guard + `SA`/`CH` parsing in `app/routers/health.py`, and hardened OwnTracks batch list parsing + sparse-day filtering in `app/routers/location.py`.

## v3.1.4 (2026-12-21)
- **Memory Optimization (Render 512 MB OOM Fix):**
  - Streamed SHA-256 hashing table-by-table in `app/cloud_persistence.py` and encoded Gist PATCH payload once as UTF-8 `bytes` (`content=body_bytes`) with explicit cleanup + `gc.collect()` to eliminate 4–5x duplicate in-RAM copies during backups/restores.
  - Lowered `_HEALTH_SUMMARY_MAX_KEYS` from `32` to `6` in `app/routers/health.py` to cap multi-year intraday series cache growth.
  - Made `GET /api/transactions` return `has_receipt` boolean flag instead of full base64 receipt images, added lazy `GET /api/transactions/{tx_id}/receipt`, and updated `openTransactionInspector()` in `static/js/app.js` to fetch receipts on demand.
  - Ran heavy background jobs (`calendar_full_sync`, `strava_sync`, `db_retention_prune`, `nightly_backup`) sequentially with `gc.collect()` in `app/main.py` `_reminder_worker()` to reduce peak RAM.

## v3.1.3 (10 Targeted Bug Fixes & Windows Test Stability — 2026-12-20)
- **Finance & Overview JS (`static/js/app.js`):**
  1. Sửa phụ đề KPI Tài chính luôn rơi về `"vs prev month"` (dùng `forecast_expense` / `total_transactions` / `All-time spend`) và hiển thị `#cardSavingsDeltaPill` dạng `tabular-nums` thuần khi `balance_mom_pct` null thay vì mũi tên MoM giả.
  2. Mở rộng cột `Amount` của bảng Transactions (`w-[118px] sm:w-[132px]`) để không cắt số tiền VND `>= 10.000.000 ₫` trong `table-fixed`.
  3. Chống xung đột `Escape` keydown listener giữa `app.js` và `shadcn_ui.js`, đóng sạch `#txInspectorModal` mà không đóng kép modal phía dưới.
- **Health & Routes JS (`static/js/health_sync.js`, `static/js/location_tracker.js`):**
  4. Không tạo 3 instance Chart.js ẩn khi các card Health đang thu gọn (`_healthExpandedCards`) và escape HTML `<option>` ngày.
  5. Escape chuỗi khuyến nghị AI trong `renderDoctorReview()` (`escapeHtmlStr(r)`) trước khi gán `innerHTML`.
  6. Bỏ chọn DOM dễ gãy `el.previousElementSibling` trong `renderSavedPlaces()` (tìm heading trực tiếp trên `cardEl.children`) và bổ sung `dark:` cho nút `Export .otrc`, divider và tiêu đề Saved Places.
- **Backend & AI (`app/routers/finance_accounts.py`, `app/routers/calendar.py`, `app/ai/ai_tools.py`, `tests/test_core.py`):**
  7. Offload mã hóa base64 + lưu DB trong `async def upload_transaction_receipt` sang `asyncio.to_thread(...)` để tránh block event loop.
  8. Trả `(gid, st_eff, en_eff)` từ `_update_local()` trong `update_calendar_event` để đồng bộ Google Calendar dùng đúng giờ `00:00`/`23:59` cho sự kiện `all_day`.
  9. Sửa tên helper PR trong `query_health_anomalies_and_prs` từ `compute_health_prs` -> `compute_health_personal_records`.
  10. Bắt `ValueError` cho `date_to` không chuẩn ISO trong `query_journal` (fallback về `today_iso`) và xử lý dứt điểm lỗi khóa handle tạm `WinError 32` trong `tests/test_core.py` (`cancel_gist_backup()` + stub backup timer trong `test_web_ai_chat_endpoints`).

---

## v3.1.2 (Cluster 3 Polish & Mobile Fixes — 2026-12-20)
- **CSS Responsive & Polish (`static/css/style.css`):** Chuyển layout đẩy `.ai-chat-drawer` sang `>=1024px` (màn hình tablet `768px–1023px` giữ dạng overlay để tránh bóp nội dung), mở rộng compact header sang `<=767px`, tinh chỉnh padding đáy `#mainScrollArea` và đồng bộ thanh cuộn `4px`.
- **Shell, AI Drawer, SW & Sync (`static/index.html`, `ai_chat_drawer.js`, `sw.js`, `realtime_sync.js`):** Bổ sung `aria-hidden="true"` + `inert` cho `#aiChatDrawer` khi đóng, chặn `Escape` đóng kép khi có modal nổi phía trên, gỡ `self.skipWaiting()` khỏi SW `install` để kích hoạt qua nút Reload, dừng retry WebSocket khi offline và bổ sung dark mode cho badge/arrows/settings.
- **Health & Routes (`static/js/health_sync.js`, `static/js/location_tracker.js`):** Sửa `dashHealthCalories` -> `dashHealthKcal`, trì hoãn vẽ Chart.js/Leaflet tab `streams` đến khi mở + guard race theo workout ID, dùng `escapeHtmlStr`, khôi phục icon nút `AI Review`, giữ cache 365 ngày; thêm `routeRenderToken`, `id="leaflet-js"` chống nạp kép, gộp điểm OSRM + cooldown 60s, xóa shimmer kẹt khi fetch lỗi và sửa null-guard ETA.
- **Planner, HUST, SpeakUp & System Health (`life_hub.js`, `hust_academic.js`, `english_tracker.js`, `system_health.js`):** Bảo toàn preset Pomodoro `50m`, chuyển `quickAddDetectedSub` sang `data-*`, dùng `_localDateIso()` sửa lệch ngày UTC+7, hiện `+ subtask` trên thiết bị chạm, tự đóng menu `•••`; cho phép `0%` QT weight và gắn skeleton HUST đúng DOM; thêm `closeSm2ReviewCard()`, đồng bộ counter/actions SpeakUp; bật `?include_remote=true` + đếm bảng sai khác ở Backup Diff.
- **Backend (`app/routers/subscriptions.py`, `app/routers/location.py`, `app/ai/telegram_actions.py`):** Import `Tuple`, sửa `is_all_day` -> `all_day`, và lọc nhiễu/cụm tọa độ `~15m` trước khi gọi OSRM `/match`.

---

## v3.1.1 (Cluster 1 & 2 Bug Fixes — 2026-12-20)
- **CSS & Layout (`static/css/style.css`):** Khôi phục `.bui-cal-ring-flash::after`, bỏ `!important` đè `dark:*`/`hover:*` (Overview Pulse, `#dashExamNextBadge`, Health Score, AI Drawer), bổ sung `html.dark` parity, sửa stacking `z-index` popup/popover so với modal `z-[1100]`, sửa clipping 52px dưới đáy `body.calendar-locked-view` (`flex: 1 1 0%`), xếp dọc `details.apple-inset-row` (Debts), định nghĩa `.apple-card` và reset biến dark mode trong `@media print`.
- **HTML & AI Drawer (`static/index.html`, `static/js/ai_chat_drawer.js`):** Đóng thẻ `<div>` bị thiếu quanh `#plannerTodosKpis` để hết lệch DOM `#plannerHabitsView`, bổ sung class `dark:` cho 9 modal + `#calFeedDropdown` + bong bóng AI/nút `#aiChatMemoryBtn`, nâng overlay modal lên `z-[1100]` (`#globalCategoryPicker` `z-[1150]`).
- **Finance, Debts & XCalendar JS (`static/js/app.js`, `static/js/calendar_budgets.js`):** Đồng bộ thanh segmented `#transTypeSegBar` không nhân đôi, sửa `toggleRefundTransaction` sang `PUT` + `refreshDashboard()`, hỗ trợ thumbnail & preview `data:image/` bằng Blob URL trong `#txInspectorModal`, dọn Note row `flex-col`, sửa `getLocalTodayIso()` cho Cashflow/Calendar, sửa mobile Budgets width, scroll XCalendar & modal `All day`.
- **Backend & AI Queries (`app/routers/health.py`, `app/main.py`, `app/routers/calendar.py`, `app/routers/system_health.py`, `app/ai/*`):** Xóa 5x route/function lặp & khôi phục `return`/`invalidate_health_summary_cache()` trong `post_manual_health`, miễn PIN `/api/webhook/health-connect`, trả `receipt_url` trong `GET /api/transactions` & lưu `note` trong `create_transaction()`, lưu `all_day` trong Calendar create/update, chuẩn hóa `fallback_rate` về tỉ lệ `0..1`, sửa cột SQL trong `telegram_bot.py`/`telegram_briefings.py`/`ai_tools.py`.

---

# THÔNG TIN PHIÊN BẢN 3.1.0 (Life Hub OS)
**Mã phiên bản (SemVer):** `v3.1.0`  
**Cấp độ thay đổi:** `MINOR` — Tinh giản & Hoàn thiện Giao diện Apple Minimalism 50 hạng mục (`#1`–`#50`) trên nền v3.0.0  
**Thời gian tạo:** 2026-12-20 10:20:00  
**Tiêu đề:** Life Hub OS v3.1.0: Chuẩn hóa CSS Tokens & Dark Contrast, Shell/Overview/AI Drawer tinh gọn, Finance/Calendar/Health/Routes/HUST/SpeakUp/Journal Minimalism & Print Stylesheet

---

## 🎨 Chi tiết 50 hạng mục nâng cấp Minimalism (`v3.1.0` — `#1`–`#50`)

### 1. CSS Design System, Tokens, Typography & Print (`#1`–`#10`) — `static/css/style.css`, `static/index.html`
- **Dọn dẹp CSS & Tokens (`#1`–`#4`):** Xóa các selector chết pre-v2.106.0 (`.sidebar-wave-svg`, `.bui-cal-tray`, `.bui-cal-cell*`, `.card-vintage`, `--vintage-*`, `.ripple-wave`), thay `vintage` Tailwind config bằng token ngữ nghĩa (`canvas`, `surface`, `muted`, `ink`, `ink-muted`, `sage`, `hairline`), đồng bộ `warm-dark` + `dark` ngay `<head>` boot script, nâng Dark `--soft-text-subtle: #8A928C` đạt tương phản WCAG và route `.bui-contrib-tooltip`/`.sc-toast-*-dot` qua biến ngữ nghĩa.
- **Typography, Controls, Motion & Print (`#5`–`#10`):** Đặt sàn chữ `--text-micro: 11px` (nâng toàn bộ `text-[8px]`/`text-[9px]`/`text-[10px]` -> `text-[11px]`), loại bỏ Google Fonts CDN preload để khởi động offline hoàn toàn, làm dịu heatmap 53 tuần `.bui-contrib-grid` bằng `color-mix()` + vòng focus inset, chuẩn hóa `--control-h: 32px` & viền hairline `0.5px`, hạ `.custom-dropdown-menu` `z-index` xuống `1080`, gom đường cong chuyển động về `cubic-bezier(0.32, 0.72, 0, 1)`, hoàn thiện `prefers-reduced-motion` (`transform: none`) và thêm `@media print`.

### 2. Shell, Overview Bento, Offline Sync, Spotlight & AI Drawer (`#11`–`#20`) — `static/index.html`, `shadcn_ui.js`, `overview_bootstrap.js`, `ai_chat_drawer.js`, `offline_sync.js`, `realtime_sync.js`, `sw.js`
- **Shell, Overview & Offline PWA (`#11`–`#17`):** Đồng nhất 4 card Overview & `#dashQuickTodoTitle` về `.apple-card`/`border-black/[0.06]`, bỏ filler caption dư thừa trên Pulse tiles, ẩn `#dashHeroQuote` trên màn hẹp, xóa `#sidebarDashBadge`/`#sidebarTodosBadge`, chuyển `#offlineQueueBadge` thành nút bấm kích hoạt `flushOfflineQueue()`, địa phương hóa `#swUpdateBanner` (`Update ready` / `Reload`) kèm `applySwUpdate()` (`SKIP_WAITING`), và sửa `clearOverviewSkeletons(ok)` fallback về `'—'` khi lỗi fetch.
- **Mobile Sheet, Modals, Spotlight & AI Drawer (`#16`–`#20`):** Bổ sung highlight `aria-[selected=true]` + hiệu ứng đóng/mở mượt cho `#mobileMoreNavSheet`, thay emoji `🌙` bằng Lucide `moon`, đồng bộ input `#pinLockOverlay`/`#calendarEventModal`/`#hustCourseModal`, rút gọn Spotlight `.sc-cmd-footer` (ẩn trên mobile) và chỉ hiện Quick Actions + tab gần đây khi chưa gõ tìm kiếm; thay `🗣️` trong AI Drawer bằng Lucide `mic`, chuyển chọn Persona trong `#aiMemoryPanel` sang `.apple-segmented` và thu gọn `#aiTokenBudgetInput` sau nút `"Edit limit"` (`#aiTokenBudgetEditBtn`).

### 3. Finance, Budgets, Debts, Subscriptions & XCalendar (`#21`–`#30`) — `static/js/app.js`, `static/js/calendar_budgets.js`, `static/js/life_hub.js`
- **Finance, Debts & Subscriptions (`#21`–`#27`):** Ẩn `#financeAccountsGoalsHost` khi trống, gom Export CSV/Report cạnh `+ Add Tx`, bỏ chữ lặp `Savings rate` & subtitle `"Tap to inspect"`, giới hạn `#categoryLegendList` top 5 kèm `"Show all"`, thêm `.skeleton-shimmer` cho Cashflow, nâng cấp `#txInspectorModal` với `.apple-inset-row` & thumbnail biên lai, thêm 3-way `.apple-segmented` `#transTypeSegBar` + `#transNote`, gom nhóm nút Subscriptions + `<details>` lịch sử gia hạn + menu `•••`, và gộp các khoản nợ đã tất toán vào `"Settled (N)"` + căn thẳng cột lưới Budgets.
- **XCalendar (`#28`–`#30`):** Chuẩn hóa nút `#xcalTodayCookieBtn` (`Today`), bỏ mũi tên `‹ ›` trùng trên Schedule sticky header, làm phẳng `#calEventPopover` với icon Lucide, đưa chuyển chế độ xem mobile lên `.xcal-topbar` và ẩn `.xcal-bottom-dock`, làm dịu chip ngày lễ & `.xcal-now-line`, thêm `.material-chrome` cho `#xcalSearchResults` và nút gạt `#calEvAllDay` trong `#calendarEventModal`.

### 4. Planner, Health, Routes, HUST, SpeakUp, Journal & System Health (`#31`–`#50`) — `health_sync.js`, `location_tracker.js`, `life_hub.js`, `hust_academic.js`, `english_tracker.js`, `system_health.js`
- **Planner, Health & Routes (`#31`–`#39`):** Xóa bộ đếm `_focusTimerState` trùng lặp để dùng chung `lifeState.pomo*`, ẩn badge subtask khi = 0, bỏ `#plannerHabitsKpis` thừa & emoji ưu tiên; chuyển `D/W/M/Y/Schedule` vào ngăn mở rộng `[data-health-detail]`, chỉ hiện `[id^="healthDoc"]` & `#healthV3Host` khi có dữ liệu/bất thường, thu gọn Quick Log sau nút `+ Log` và làm phẳng `Workout Calendar`; bỏ `normalizeRoutesHeadings()` FOUC patch, chuyển nhãn Routes sang tiếng Anh trực tiếp và làm phẳng `#commuteStatsRow`.
- **HUST, SpeakUp, Journal & System Health (`#41`–`#50`):** Ưu tiên `qt_weight`/`ck_weight` kèm `#hustWeightPresetBar` (`30/70`, `40/60`, `50/50`), sửa `colspan="10"` cho `#hustModulesTableBody`, bỏ SVG `.uiverse-cbx` & emoji thừa; thay toàn bộ emoji JS SpeakUp bằng Lucide, gộp ôn tập SM-2 vào tab `Flashcards` (`Due (SM-2)`), dịu hiệu ứng nút ghi âm & thanh điểm 4 cột; bỏ footer nút lưu cồng kềnh ở Journal để dùng auto-save + `#journalSaveStatus` & mood text thuần; làm phẳng 6 hàng `#systemHealthPanel` trong `.apple-inset-group` và làm mờ mục `Δ 0` khi preview backup.

---

# THÔNG TIN PHIÊN BẢN 3.0.0 (Life Hub OS)
**Mã phiên bản (SemVer):** `v3.0.0`  
**Cấp độ thay đổi:** `MAJOR` — Đại tu Hệ thống 50 hạng mục (#1–#50: Versioned Migrations, Circuit Breaker, Offline PWA, Modular Routers, SM-2, Health Connect & CI/E2E)  
**Thời gian tạo:** 2026-12-20 08:40:00  
**Tiêu đề:** Life Hub OS v3.0: Kiến trúc DB Migration v11, Turso Circuit Breaker, Offline-First PWA, 5 Module Mở rộng Tài chính/Sức khỏe/Lộ trình/HUST/SpeakUp & CI/Playwright Gate

---

## 🛠️ Chi tiết 50 hạng mục nâng cấp (v3.0.0 — #1–#50)

### 1. Kiến trúc Core, Migration, Turso, Bảo mật & CI (#1–#14, #46–#49)
- **Migrations v11, Indexes & Compression (`app/database.py`, `app/migrations/`):** Bảng `schema_migrations` (`CURRENT_SCHEMA_VERSION = "2026-12-20-v11"`), runner `run_migrations()`, 4 composite indexes (`idx_tx_date_type_cat`, `idx_loc_date_tst`, `idx_todos_status_due`, `idx_habit_logs_hid_date`), và `compress_json_blob`/`decompress_json_blob`.
- **Turso Circuit Breaker, Gist Throttle & Sync Delta (`app/turso_client.py`, `app/cloud_persistence.py`, `app/main.py`, `app/core/sync_helpers.py`):** Circuit breaker (ngắt sau 5 lỗi liên tiếp, 30s half-open) + `execute_pipeline_async()`; Gist cold cooldown 15 phút khi Turso bật; delta export `?since=<ISO>`, merge cấp trường `transactions`, và `POST /api/sync/trigger` trả `200 {"status": "skipped"}` khi local offline/chưa cấu hình secret.
- **Modular Router, Crypto, Maintenance & CI (`app/routers/finance_accounts.py`, `app/crypto_utils.py`, `app/maintenance.py`, `.github/workflows/ci.yml`):** Push VAPID/subscriptions, `rotate-secrets` (Fernet + PBKDF2), `/api/backup/preview-diff`, `compute_system_alerts()`, và GitHub Actions CI chạy JS check + unittest + Golden Evals.

### 2. Finance, Health, Commute, HUST, Planner & SpeakUp (#15–#43)
- **Finance & Subscriptions (`app/routers/finance_accounts.py`, `subscriptions.py`, `finance_extras.py`):** Bảng `accounts`, `savings_goals`, `ledger_audit_logs`, `fx_rates`, tải biên lai `/api/transactions/{id}/receipt`, xuất báo cáo CSV/HTML (`/api/finance/export-report`), và phát hiện định kỳ (`/api/subscriptions/detect-recurring`).
- **Health Connect, GPX, Anomalies & PRs (`app/routers/health.py`):** Webhook `/api/webhook/health-connect`, độ ưu tiên nguồn `_SOURCE_PRIORITY`, nạp `.gpx` (`/api/health/workouts/upload-track`), cảnh báo bất thường (`/api/health/anomalies`), ghi nhanh nước/cân nặng (`/api/health/quick-log`), và kỷ lục cá nhân (`/api/health/prs`).
- **Location/Commute, HUST, Calendar, Planner & SpeakUp (`location.py`, `commute.py`, `hust_academic.py`, `calendar.py`, `english.py`):** Lọc outlier tốc độ >120 km/h & `acc > 100m`, phân loại phương tiện, `/api/commute/analytics`, xuất `.otrc` (`/api/location/owntracks-config`), trọng số `qt_weight`/`ck_weight` + `/api/hust/import-csv`, `gcal_sync_token`, subtasks (`/api/todos/{id}/subtasks`), Pomodoro (`/api/focus/sessions`), và thẻ SM-2 (`/api/english/vocab/due`, `/review`).

### 3. AI Tools, Offline PWA & Kiểm thử (#8, #14, #44–#45, #50)
- **AI v3.0 (`app/ai/ai_tools.py`, `telegram_briefings.py`, `telegram_bot.py`):** 5 tool mới (`query_accounts_and_goals`, `query_recurring_candidates`, `query_health_anomalies_and_prs`, `query_commute_analytics`, `query_vocab_due`), lệnh `/goals`, `/sm2`, `/anomalies`, `/audit`, và `check_and_send_system_alerts()`.
- **Offline PWA & UI v3.0 (`static/js/offline_sync.js`, `static/sw.js`, `static/manifest.json`, `static/index.html`, `static/js/*.js`):** Hàng đợi IndexedDB offline + đồng bộ khi online, `lifehub-v3.0.0`, banner cập nhật SW, phím tắt manifest, hỗ trợ `Escape`/reduced-motion, cùng bộ kiểm thử `tests/test_v3_0_system_upgrades.py` và `tests/e2e_playwright_smoke.py`.

---

# THÔNG TIN PHIÊN BẢN 2.106.1 (Life Hub OS)
**Mã phiên bản (SemVer):** `v2.106.1`  
**Cấp độ thay đổi:** `PATCH` — Sửa nhanh 5 điểm người dùng phản hồi qua video (`2026-12-20 08-02-47.mp4`)  
**Thời gian tạo:** 2026-12-20 08:15:00  
**Tiêu đề:** Làm sạch Cashflow/Budgets/Transactions, khôi phục card lưới Subscriptions, sửa Calendar Schedule & Day/3Day/Week, snap đường Routes map & thêm cột Hệ số học phần HUST

---

## 🛠️ Chi tiết Thay đổi
- **Finance (`static/js/app.js`, `static/js/calendar_budgets.js`, `static/index.html`):**
  - Biểu đồ Cashflow bỏ hẳn các vạch stub ở những ngày `income === 0` / `expense === 0`.
  - Thanh tiến độ Budgets sửa nền track từ biến mực tối (`--soft-muted`) sang nền sáng `#EFECE6` (dark mode `bg-white/15`) để dễ phân biệt phần đã tiêu và còn lại.
  - Ẩn 2 pill `Whole month` và `137 items` khỏi tiêu đề card Transactions.
- **Subscriptions (`static/js/life_hub.js`):** Khôi phục hiển thị `#subscriptionsGrid` về dạng lưới card đa cột trực quan (hiển thị rõ tên, chu kỳ, hạn còn lại, giá, thanh tiến độ chu kỳ, lịch sử gia hạn và nút `Renew / Edit / Delete`).
- **Calendar (`static/js/calendar_budgets.js`):**
  - `_xcalParseTimeMinutes` chuyển các sự kiện cả ngày (`00:00 - 23:59` hoặc `>= 23h`) lên dải `All day` thay vì vẽ khối dọc kín 24 giờ trên Day / 3 Day / Week.
  - Header tháng `sticky` ở chế độ Schedule dùng `z-20` và nền `.material-chrome` đục tránh bị chữ/thẻ đè cắt.
- **Routes Map (`static/js/location_tracker.js`):** Gom cụm các điểm GPS đứng yên trong bán kính `70m` thành 1 chấm gọn (bỏ mạng nhện), và dùng OSRM Map Matching (`/match/v1/driving/...`, kèm cache theo ngày và fallback polyline) để vẽ lộ trình bám sát đường đi.
- **HUST Academic (`static/js/hust_academic.js`, `static/index.html`):** Bổ sung cột **`Hệ số`** (`QT/CK`, VD `50/50`, `40/60`, `30/70`) theo bảng trọng số chuẩn HUST cho cả bảng học phần chuẩn và mô đun tự chọn.
