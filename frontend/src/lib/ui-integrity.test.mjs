/**
 * UI integrity regression guards.
 *
 * These tests pin the remediation of the Frontend Integrity Audit findings
 * (F-01…F-05): no fake success, no fabricated zeros, honest scope claims,
 * explicit error states, and accessible toast semantics. They assert against
 * source because the test harness is node:test without a DOM renderer.
 */
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';

const read = (relativePath) =>
  readFileSync(new URL(relativePath, import.meta.url), 'utf8');

const footer = read('../components/ui/footer.tsx');
const dashboard = read('../app/(dashboard)/dashboard/page.tsx');
const toaster = read('../components/ui/toaster.tsx');
const reviews = read('../app/(dashboard)/reviews/page.tsx');
const reviewDetailPage = read('../app/(dashboard)/reviews/[id]/page.tsx');
const profile = read('../app/(dashboard)/profile/page.tsx');
const analytics = read('../app/(dashboard)/settings/analytics/page.tsx');
const chatState = read('./chat-state.ts');
const messageBubble = read('../app/(dashboard)/chat/_components/message-bubble.tsx');
const modelPicker = read('../app/(dashboard)/chat/_components/model-picker.tsx');
const chatShell = read('../app/(dashboard)/chat/_components/chat-shell.tsx');
const chatPage = read('../app/(dashboard)/chat/page.tsx');
const persistentChatShell = read('../app/(dashboard)/chat/_components/persistent-chat-shell.tsx');
const chatContextUsage = read('../app/(dashboard)/chat/_components/chat-context-usage.tsx');
const chatTopBar = read('../app/(dashboard)/chat/_components/chat-top-bar.tsx');
const modelIdentityBadge = read('../app/(dashboard)/chat/_components/model-identity-badge.tsx');
const rootLayout = read('../app/layout.tsx');
const providers = read('../app/providers.tsx');
const chatStore = read('../store/useChatStore.ts');
const themeStore = read('../store/useThemeStore.ts');
const adminThemeStore = read('../store/useAdminThemeStore.ts');
const authStore = read('../store/useAuthStore.ts');
const modelIcon = read('../components/ui/model-icon.tsx');
const adminKllm = read('../app/admin/(console)/kllm/page.tsx');
const adminModels = read('../app/admin/(console)/models/page.tsx');
const settingsKllm = read('../app/(dashboard)/settings/kllm/page.tsx');
const providerBrand = read('../components/ui/provider-brand.tsx');
const repositoriesPage = read('../app/(dashboard)/repositories/page.tsx');
const repositoryConfigModal = read('../components/shared/repository-config-modal.tsx');
const dateRangeFilter = read('../components/shared/date-range-filter.tsx');

// ─── F-01: fake newsletter subscription removed ───────────────────────────────

test('footer has no newsletter subscription feature', () => {
  assert.doesNotMatch(footer, /onSubscribe/i);
  assert.doesNotMatch(footer, /newsletter/i);
  assert.doesNotMatch(footer, /Subscrib/i);
});

test('footer has no randomized or simulated subscription success', () => {
  assert.doesNotMatch(footer, /Math\.random/);
  assert.doesNotMatch(footer, /Subscribed\. Check your inbox/);
  assert.doesNotMatch(footer, /console\.log\(`Subscribing/);
  assert.doesNotMatch(footer, /setTimeout\(resolve/);
});

test('footer navigation and branding remain', () => {
  assert.match(footer, /usefulLinks\.map/);
  assert.match(footer, /socialLinks\.map/);
  assert.match(footer, /All rights reserved/);
  assert.match(footer, /export const Footer/);
});

// ─── F-02: failed stats are never shown as zero ──────────────────────────────

test('dashboard metric fallbacks are honest, not zero', () => {
  assert.match(dashboard, /metricDisplay\(stats\?\.connected_repos\)/);
  assert.match(dashboard, /metricDisplay\(stats\?\.total_prs_reviewed\)/);
  assert.match(dashboard, /metricDisplay\(stats\?\.total_completed_reviews\)/);
  assert.doesNotMatch(dashboard, /stats\?\.\w+ \?\? 0/);
});

test('dashboard issues-caught value is unknown, not zero, without stats', () => {
  const match = dashboard.match(
    /const issuesCaughtValue = !stats\s*\?\s*'—'/,
  );
  assert.ok(match, 'issuesCaughtValue must fall back to "—" when stats are unavailable');
});

test('severity rail only renders from genuine stats and stays wired', () => {
  assert.match(dashboard, /issues_caught_available && \(\s*<SeverityRail/);
  assert.match(dashboard, /critical: stats\.critical_count/);
  assert.match(dashboard, /suggestions: stats\.suggestions_count/);
});

// ─── F-03: accessible toast announcements ────────────────────────────────────

test('toaster exposes polite and assertive live regions', () => {
  assert.match(toaster, /role="alert" aria-live="assertive"/);
  assert.match(toaster, /role="status" aria-live="polite"/);
});

test('toaster uses exactly two sibling live regions (no nested duplicates)', () => {
  const liveRegions = toaster.match(/aria-live=/g) ?? [];
  assert.equal(liveRegions.length, 2);
});

test('toaster dismiss control has an accessible name', () => {
  assert.match(toaster, /aria-label="Dismiss notification"/);
});

test('toaster keeps error and non-error toasts in separate regions', () => {
  assert.match(toaster, /t\.type === 'error'\)\.map\(toastView\)/);
  assert.match(toaster, /t\.type !== 'error'\)\.map\(toastView\)/);
});

// ─── F-04: reviews page scope claim matches the fetch ────────────────────────

test('reviews page does not claim to show all reviews', () => {
  assert.doesNotMatch(reviews, /All AI code reviews/);
  assert.match(reviews, /up to 100 shown/);
});

// ─── F-05: profile API failures are not rendered as empty ────────────────────

test('profile does not convert provider/api-key failures into empty data', () => {
  assert.doesNotMatch(profile, /catch\(\(\) => \[\]\)/);
  assert.doesNotMatch(profile, /catch\(\(\) => \[\] as/);
});

test('profile surfaces a load error with a retry action', () => {
  assert.match(profile, /setLoadError\(true\)/);
  assert.match(profile, /<ErrorBanner/);
  assert.match(profile, /Retry/);
  assert.match(profile, /void fetchData\(\)/);
});

test('profile empty state is only shown when loading succeeded', () => {
  assert.match(profile, /loadError \? \(/);
  assert.match(profile, /<ConnectedProviders providers=\{activeProviders\} loading=\{loading\} \/>/);
});

// ─── Phase 6 sweep: same-class issues fixed nearby ───────────────────────────

test('analytics error metrics are unknown, not zero, without data', () => {
  assert.doesNotMatch(analytics, /total_errors \?\? 0/);
  assert.doesNotMatch(analytics, /error_rate \?\? 0/);
  assert.match(analytics, /totalErrors !== undefined \? totalErrors\.toLocaleString\(\) : '—'/);
  assert.match(analytics, /requestsLoaded \? totalRequests\.toLocaleString\(\) : '—'/);
});

test('no fake subscription success remains anywhere in the tested surfaces', () => {
  for (const source of [footer, dashboard, toaster, reviews, profile, analytics]) {
    assert.doesNotMatch(source, /Subscribed\. Check your inbox/);
  }
});

// ─── Model icon identity: every surface carries provider provenance ───────────

test('assistant response header builds its icon identity from full provenance', () => {
  assert.match(messageBubble, /responseModelIdentity\(message, metrics\?\.model\)/);
  assert.match(messageBubble, /modelIdentity=\{responseModel\}/);
  assert.doesNotMatch(messageBubble, /\{\s*key:\s*metrics\.model\s*\}/);
});

test('no ModelIcon call site passes a bare key-only identity', () => {
  const sources = [
    messageBubble,
    modelPicker,
    adminKllm,
    adminModels,
    settingsKllm,
  ];
  for (const source of sources) {
    assert.doesNotMatch(source, /<ModelIcon\s+model=\{\{\s*key:\s*[^,}\n]+\s*\}\}/);
  }
});

test('admin and settings model tables pass explicit provider provenance', () => {
  assert.match(adminKllm, /provider: KLLM_PROVIDER/);
  assert.match(adminModels, /provider: override\.provider_slug/);
  assert.equal((settingsKllm.match(/provider: KLLM_PROVIDER/g) ?? []).length, 2);
  assert.match(modelPicker, /resolveSelectedModel\(models, value\)/);
  assert.match(chatState, /export function resolveSelectedModel/);
});

test('unknown-family models keep the real provider brand, not kLLM', () => {
  assert.match(chatState, /if \(provider && provider !== KLLM_PROVIDER\) return provider/);
});

test('the chat header and composer share stale-key identity resolution', () => {
  assert.match(chatShell, /resolveSelectedModel\(visibleModels, activeChat\?\.model\)/);
  assert.match(modelPicker, /resolveSelectedModel\(models, value\)/);
});

test('chat requests send a canonical key while attribution keeps the requested key', () => {
  assert.match(chatShell, /model: canonicalModelKey\(chat\.model\)/);
  assert.match(chatShell, /model: chat\.model/); // stored provenance on the turn
  assert.match(chatState, /export function canonicalModelKey/);
});

test('editing the final answer does not warn about a removed later turn', () => {
  assert.match(chatShell, /if \(plan\.laterTurnCount > 0\)/);
  assert.match(chatShell, /editPrompt\(pendingEdit\.plan\.laterTurnCount\)/);
  assert.match(chatState, /const replacedAnswer = replaced\[0\]\?\.role === 'assistant'/);
});

test('edit undo snapshots and restores response telemetry', () => {
  assert.match(chatShell, /metrics: metricsSnapshot/);
  assert.match(chatShell, /return \{ \.\.\.next, \.\.\.undo\.metrics \}/);
});

test('touch devices keep message actions visible with larger targets', () => {
  assert.match(messageBubble, /\[@media\(hover:none\)\]:opacity-100/);
  assert.match(messageBubble, /\[@media\(hover:none\)\]:h-10/);
  assert.match(messageBubble, /\[@media\(hover:none\)\]:min-w-10/);
});

test('model icons never ship a Hugging Face family mark', () => {
  assert.doesNotMatch(chatState, /huggingface/i);
  assert.doesNotMatch(modelIcon, /HuggingFace/);
});

// Hydration safety: the only pre-hydration DOM write is the theme boot script,
// which applies the resolved theme class before first paint (no flash, no
// theme-color mismatch). Resolution order: stored value, else the OS
// preference via matchMedia, else dark. ThemeProvider re-syncs the store after
// hydration so React state and the selector agree.
test('the root layout resolves the stored theme or OS preference before hydration', () => {
  assert.match(rootLayout, /<html lang="en" suppressHydrationWarning>/);
  assert.match(rootLayout, /THEME_BOOT_SCRIPT/);
  assert.match(rootLayout, /localStorage\.getItem\(isAdmin \? "revora-admin-theme" : "revora-theme"\)/);
  assert.match(rootLayout, /prefers-color-scheme: light/);
  assert.match(rootLayout, /theme-color/);
  assert.match(rootLayout, /#f4f6fb/);
  assert.match(rootLayout, /#0a1020/);
  // The store's initial theme must stay render-stable (dark) so SSR and the
  // first client render agree; the OS preference is applied post-hydration.
  assert.match(themeStore, /theme: 'dark'/);
  // Keep the boot script inside the hydration root. In <head> React can recreate
  // it client-side, which logs "Encountered a script tag while rendering React".
  assert.doesNotMatch(rootLayout, /<head[\s>]/);
  assert.ok(
    rootLayout.indexOf('dangerouslySetInnerHTML={{ __html: THEME_BOOT_SCRIPT }}') >
      rootLayout.indexOf('<body'),
  );
});

test('browser-persisted stores skip synchronous rehydration', () => {
  assert.match(themeStore, /skipHydration: true/);
  assert.match(adminThemeStore, /skipHydration: true/);
  assert.match(authStore, /skipHydration: true/);
  assert.match(providers, /persist\.rehydrate\(\)/);
  assert.match(providers, /setPreferencesHydrated\(true\)/);
  assert.match(providers, /return restoreSession\(\)/);
});

test('temporary chat ids are created after mount, not during module init', () => {
  assert.match(chatStore, /\.\.\.createEmptyChatState\(\)/);
  assert.match(chatShell, /if \(!activeId\) ensureActiveChat\(\)/);
});

test('the chat page gates query-dependent markup until after mount', () => {
  assert.match(chatPage, /useSyncExternalStore\(subscribeMounted, getClientMounted, getServerMounted\)/);
  assert.match(chatPage, /const getServerMounted = \(\) => false/);
  assert.match(chatPage, /if \(!mounted \|\| modesQuery\.isPending/);
});

// Both chat modes share the same top bar and context meter so controls stay
// anchored when toggling between Temporary and Persistent.
test('chat shells share the top bar and context meter', () => {
  assert.match(chatTopBar, /from '\.\/chat-context-usage'/);
  assert.match(chatTopBar, /<ChatContextUsage/);
  assert.match(chatTopBar, /<ModelIdentityBadge/);
  assert.match(chatTopBar, /<ChatModeSwitch/);
  assert.match(chatShell, /<ChatTopBar/);
  assert.match(persistentChatShell, /<ChatTopBar/);
  assert.match(chatContextUsage, /ContextMeter/);
});

test('persistent context is derived per conversation from shared helpers', () => {
  assert.match(persistentChatShell, /withPendingChatDraft\(base, draft\)/);
  assert.match(persistentChatShell, /nextRequestContextMeter\(contextChat/);
  assert.match(persistentChatShell, /includeIncompleteMarkers: false/);
  assert.match(persistentChatShell, /historicalTokens: lastAssistantId \? metrics\[lastAssistantId\]\?\.contextUsed/);
  assert.match(chatState, /export function withPendingChatDraft/);
  assert.match(chatState, /export function nextRequestContextMeter/);
});

// Temporary/Persistent header parity: model badge stays left of the mode switcher,
// and provider reachability banners render in persistent chat too.
test('chat top bar keeps model badge after mode switcher on the left', () => {
  const switchIndex = chatTopBar.indexOf('<ChatModeSwitch');
  const badgeIndex = chatTopBar.indexOf('<ModelIdentityBadge');
  assert.ok(switchIndex >= 0, 'ChatTopBar should render ChatModeSwitch');
  assert.ok(badgeIndex >= 0, 'ChatTopBar should render ModelIdentityBadge');
  assert.ok(switchIndex < badgeIndex, 'ModelIdentityBadge should come after ChatModeSwitch');
  // Row 1 is the flex row itself: justify-between, and h-16 on desktop so its
  // bottom edge aligns with the sidebar logo header.
  assert.match(chatTopBar, /justify-between/);
  assert.match(chatTopBar, /md:h-16/);
});

test('chat sub-header controls remain visible on mobile', () => {
  assert.doesNotMatch(modelIdentityBadge, /hidden md:inline-flex/);
  assert.match(modelIdentityBadge, /inline-flex/);
  assert.match(modelIdentityBadge, /min-w-0/);
  assert.match(modelIdentityBadge, /truncate/);
  assert.doesNotMatch(persistentChatShell, /hidden rounded-full border border-brand\/20 bg-brand\/5 px-2 py-1 text-\[10px\] font-medium text-brand sm:inline-flex/);
  assert.match(chatTopBar, /min-h-8/);
  assert.match(chatTopBar, /min-w-8/);
});

test('chat never shows unreachable-provider warnings', () => {
  assert.doesNotMatch(chatShell, /ChatProviderStatusBanners/);
  assert.doesNotMatch(persistentChatShell, /ChatProviderStatusBanners/);
  assert.doesNotMatch(chatShell, /unreachable right now/);
  assert.doesNotMatch(persistentChatShell, /unreachable right now/);
  assert.doesNotMatch(chatTopBar, /Managed by Revora/);
});

test('persistent chat reports model catalog unavailability like temporary chat', () => {
  assert.match(persistentChatShell, /onKllmStatusChange\?: \(unavailable: boolean\) => void/);
  assert.match(persistentChatShell, /onKllmStatusChange\(unavailable\)/);
  assert.match(chatPage, /<PersistentChatShell[\s\S]*onKllmStatusChange=\{setKllmUnavailable\}/);
});

// ─── Review model dropdown: kLLM Cloud is a first-class managed provider ───────
//
// The repository configuration modal (the Review submission model selector)
// must surface administrator-approved, ready kLLM Cloud models even when local
// kLLM is stopped. These guards pin the provider-label and managed-provider
// recognition fixes so Cloud models cannot silently disappear from the dropdown.

test('provider brand maps kllm-cloud to a human label', () => {
  assert.match(providerBrand, /'kllm-cloud': 'kLLM Cloud'/);
});

// The dialog lives in its own shared component (repository-config-modal.tsx)
// and is mounted by the repositories page; both guards below read the component
// that owns the markup.
test('repository config modal treats kllm-cloud as a managed provider', () => {
  // The managed-provider gate must recognise the cloud slug explicitly, not
  // only via the dynamic managedProviders list (which depends on a live fetch).
  assert.match(repositoryConfigModal, /selectedProvider === 'kllm-cloud'/);
});

test('repository config modal shows a cloud-aware empty-models message', () => {
  // When Cloud is selected but no models are ready, the message must name
  // kLLM Cloud rather than always saying "kLLM".
  assert.match(
    repositoryConfigModal,
    /selectedProvider === 'kllm-cloud' \? 'kLLM Cloud' : 'kLLM'/,
  );
});

test('repositories page mounts the shared managed-provider config modal', () => {
  // The extraction above must not detach the dialog from the page that wires
  // the provider catalogue into it.
  assert.match(
    repositoriesPage,
    /import \{ ConfigModal \} from '@\/components\/shared\/repository-config-modal'/,
  );
  assert.match(
    repositoriesPage,
    /<ConfigModal[\s\S]*?managedProviders=\{managedProviders\}[\s\S]*?\/>/,
  );
});

// ─── Review History: the collapsed header shows the execution count ───────────
//
// The collapsed Review History header must show how many executions belong to
// the review, without the reader having to expand the section first. These
// guards pin that contract: the count comes from the execution records (not
// from the pull request's review rows) and the history query is never gated
// behind the expanded state.

test('review history count comes from the review executions, not the review rows', () => {
  assert.match(reviewDetailPage, /reviewHistoryCountLabel\(reviewExecutionCount\(historyData\)\)/);
  // The lifecycle-row count must not be used as the execution count.
  assert.doesNotMatch(reviewDetailPage, /historyData\?\.history\?\.length/);
  assert.doesNotMatch(reviewDetailPage, /historyData\.history\.length\s*\|\|\s*0/);
});

test('review history is fetched before the section is expanded', () => {
  // Gating the query on `showHistory` left the collapsed header without any
  // data, so it could only ever render a placeholder or a wrong zero.
  const historyQuery = reviewDetailPage.match(
    /useQuery\(\{\s*queryKey: \['review-history', id\],[\s\S]*?\}\);/,
  );
  assert.ok(historyQuery, 'review history query not found');
  assert.doesNotMatch(historyQuery[0], /enabled:\s*showHistory/);
});

test('expanded executions panel and collapsed header read the same count', () => {
  assert.match(reviewDetailPage, /Executions for this review \(\{historyData\.executions\.length\}\)/);
  assert.match(reviewDetailPage, /queryClient\.invalidateQueries\(\{ queryKey: \['review-history', id\] \}\)/);
});

// ─── Date range filter: the summary names the picked days ─────────────────────
//
// `new Date('2026-12-25')` is midnight UTC, which is still December 24 in the
// Americas. The picker reads its dates as local midnight, so must the summary.

test('date range summary reads the picked days as local dates', () => {
  assert.doesNotMatch(dateRangeFilter, /new Date\((?:fromDate|toDate)\)/);
  assert.match(dateRangeFilter, /new Date\(fromDate \+ 'T00:00:00'\)/);
  assert.match(dateRangeFilter, /new Date\(toDate \+ 'T00:00:00'\)/);
});
