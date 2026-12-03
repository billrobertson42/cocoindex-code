export const meta = {
  name: 'implement-task',
  description: 'Implement one task of the local desktop search fork: scout, design if needed, build, check, adversarial review, fix until clean, check the phase gate',
  whenToUse: 'Once per task from the local desktop search plan. Args: {task, repo?, phase?, gate?, maxRounds?}',
  phases: [
    { title: 'Scout', detail: 'map the code the task touches and size it' },
    { title: 'Design', detail: 'competing approaches and a judge, only for medium or large tasks' },
    { title: 'Build', detail: 'one agent implements with tests' },
    { title: 'Review', detail: 'checks plus lens reviewers, each lens adversarially verified for medium and large tasks' },
    { title: 'Fix', detail: 'fix confirmed findings and failing checks, then review again' },
    { title: 'Gate', detail: 'check the phase exit gate through the CLI, when one is given' },
  ],
}

// ---------------------------------------------------------------------------
// Inputs
// ---------------------------------------------------------------------------
const A = args || {}
if (!A.task) throw new Error('args.task is required: one task from the plan, in a sentence or two')
const TASK = A.task
const PLAN_PHASE = A.phase || 'unspecified'
const GATE = A.gate || null
const MAX_ROUNDS = A.maxRounds || 3
const REPO = A.repo || '.'

// Project rules every agent works under. Kept here so the workflow carries them
// even before the repository has a CLAUDE.md.
const RULES = `
Project: an all-local desktop semantic search app, built as a fork of cocoindex-code
(github.com/cocoindex-io/cocoindex-code), which runs on the CocoIndex v1 engine.

Rules:
1. All local. No network access at runtime. No new dependency that downloads models,
   phones home or sends telemetry. Models load from a bundled offline Hugging Face cache
   (HF_HUB_OFFLINE=1). CocoIndex telemetry is forced off with
   COCOINDEX_DISABLE_USAGE_TRACKING=1, set before cocoindex is imported.
2. Small diff against upstream. Upstream files change only at agreed seams (the main one:
   process_file in indexer.py, where read_text() becomes an extractor call keyed by file
   suffix). New behavior goes in new modules. Modified upstream files keep their license
   header and are marked as modified. Anything generic should be shaped so it could be
   offered upstream as a pull request.
3. Keep the embedding model's Hub id (Snowflake/snowflake-arctic-embed-xs). Upstream picks
   the query prompt by matching that id in embedder_defaults.py; a file path drops it.
4. Memo keys. CocoIndex fingerprints a function by module and name only, so a change to a
   memoized function's behavior must change its memo key (see LoadedChunker in
   chunking.py) or stale results survive.
5. CLI first. Every feature is reachable and testable through the CLI before any GUI.
   'search --json' is the contract the GUI will consume. The 'eval' command measures
   retrieval with saved queries; a change to search behavior updates or reruns it.
6. Checks: run each pre-commit hook on its own with 'uv run prek run --all-files <hook-id>'
   (ids in .pre-commit-config.yaml), except gitleaks, which needs network access to install
   Go. Never run mypy or pytest outside the scope the hooks use. A failure that also happens
   on a clean checkout of the branch's base is pre-existing: report it as such; it does not
   fail the task. Tests live in tests/ and use pytest; export COCOINDEX_DISABLE_USAGE_TRACKING=1.
7. Never commit, push or open pull requests. The main session reviews and commits.
`

const ctx = `Repository: ${REPO} (run every command and edit every file there; it is a git checkout of the fork)\nTask: ${TASK}\nPlan phase: ${PLAN_PHASE}\n${RULES}`

// ---------------------------------------------------------------------------
// Schemas
// ---------------------------------------------------------------------------
const STR_LIST = { type: 'array', items: { type: 'string' } }

const SCOUT = {
  type: 'object',
  properties: {
    repoState: { type: 'string', description: 'Whether the fork code is present, and anything that must exist before this task can start' },
    summary: { type: 'string' },
    relevantFiles: STR_LIST,
    upstreamFilesToModify: STR_LIST,
    complexity: { type: 'string', enum: ['small', 'medium', 'large'] },
    suggestedApproach: { type: 'string' },
    risks: STR_LIST,
    checkCommands: STR_LIST,
  },
  required: ['repoState', 'summary', 'relevantFiles', 'upstreamFilesToModify', 'complexity', 'suggestedApproach', 'risks', 'checkCommands'],
}

const PROPOSAL = {
  type: 'object',
  properties: {
    approach: { type: 'string' },
    filesToChange: STR_LIST,
    newModules: STR_LIST,
    upstreamChanges: { type: 'string', description: 'Exactly what changes in upstream files, and why it cannot live in a new module' },
    testsToAdd: STR_LIST,
    risks: STR_LIST,
  },
  required: ['approach', 'filesToChange', 'newModules', 'upstreamChanges', 'testsToAdd', 'risks'],
}

const JUDGE = {
  type: 'object',
  properties: {
    winner: { type: 'integer' },
    rationale: { type: 'string' },
    graftedIdeas: STR_LIST,
    finalPlan: { type: 'string' },
  },
  required: ['winner', 'rationale', 'graftedIdeas', 'finalPlan'],
}

const BUILD = {
  type: 'object',
  properties: {
    filesChanged: STR_LIST,
    testsAdded: STR_LIST,
    cliChanges: { type: 'string', description: 'New or changed CLI commands and flags, or none' },
    notes: { type: 'string' },
    commitMessageDraft: { type: 'string' },
  },
  required: ['filesChanged', 'testsAdded', 'cliChanges', 'notes', 'commitMessageDraft'],
}

const CHECKS = {
  type: 'object',
  properties: {
    allPassed: { type: 'boolean' },
    failures: {
      type: 'array',
      items: {
        type: 'object',
        properties: { command: { type: 'string' }, excerpt: { type: 'string' } },
        required: ['command', 'excerpt'],
      },
    },
  },
  required: ['allPassed', 'failures'],
}

const FINDINGS = {
  type: 'object',
  properties: {
    findings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          title: { type: 'string' },
          file: { type: 'string' },
          line: { type: 'integer' },
          severity: { type: 'string', enum: ['blocker', 'major', 'minor'] },
          detail: { type: 'string', description: 'Concrete failure: input or state, then the wrong result' },
        },
        required: ['title', 'file', 'severity', 'detail'],
      },
    },
  },
  required: ['findings'],
}

const VERDICTS = {
  type: 'object',
  properties: {
    verdicts: {
      type: 'array',
      items: {
        type: 'object',
        properties: { index: { type: 'integer' }, real: { type: 'boolean' }, reason: { type: 'string' } },
        required: ['index', 'real', 'reason'],
      },
    },
  },
  required: ['verdicts'],
}

const GATE_RESULT = {
  type: 'object',
  properties: {
    passed: { type: 'boolean' },
    evidence: { type: 'string', description: 'Commands run and what they printed' },
    gaps: STR_LIST,
  },
  required: ['passed', 'evidence', 'gaps'],
}

// ---------------------------------------------------------------------------
// Review lenses
// ---------------------------------------------------------------------------
const LENSES = [
  {
    key: 'correctness',
    prompt: 'Correctness. Bugs and unhandled edge cases: unicode and very long paths, empty, huge or unreadable files, encrypted or malformed PDFs, renames and deletes during indexing, partial failures. Also stale memo keys (rule 4).',
  },
  {
    key: 'local-only',
    prompt: 'Local only (rule 1). Any runtime network access, new dependency that downloads or reports anything, model loading that is not offline, telemetry not forced off, user content written outside the app data directory.',
  },
  {
    key: 'fork-hygiene',
    prompt: 'Fork hygiene (rules 2 and 3). Upstream files changed beyond the agreed seam, logic that belongs in a new module, collisions with a user install of upstream (the ccc command, ~/.cocoindex_code), lost license headers, a changed model id, shapes that could not be offered upstream.',
  },
  {
    key: 'tests',
    prompt: 'Tests and CLI (rules 5 and 6). New behavior without tests, tests that cannot fail, failure paths untested, features not reachable from the CLI, search changes without an eval update.',
  },
  {
    key: 'scale',
    prompt: 'Desktop scale. Behavior on folders with hundreds of thousands of files: memory growth, full scans, work repeated on unchanged files, OCR or extraction cost on the main path, blocking the daemon event loop.',
  },
]

// ---------------------------------------------------------------------------
// Scout
// ---------------------------------------------------------------------------
phase('Scout')
const scout = await agent(
  `${ctx}\n\nScout this task before anyone edits code. Read the repository. If the cocoindex-code fork is not present yet, say so in repoState and describe what must be imported first; the task may be that import. List the files the task touches, which upstream files it must modify, the commands that run the checks, the risks, and size the task (small: one module and its tests; medium: several modules or one upstream seam; large: cross-cutting or new subsystem). Do not edit files.`,
  { label: 'scout', phase: 'Scout', schema: SCOUT },
)
if (!scout) throw new Error('Scout failed; nothing was changed')
log(`Scout: ${scout.complexity} task; upstream files to modify: ${scout.upstreamFilesToModify.join(', ') || 'none'}`)

// ---------------------------------------------------------------------------
// Design (medium and large tasks only)
// ---------------------------------------------------------------------------
let approach = scout.suggestedApproach
let design = null
if (scout.complexity !== 'small') {
  phase('Design')
  const ANGLES = [
    { key: 'minimal-diff', angle: 'Smallest possible change to upstream files; everything else in new modules.' },
    { key: 'upstreamable', angle: 'Shape the generic part as a pull request upstream would accept, with the desktop-specific part layered on top.' },
    { key: 'robust', angle: 'Edge cases and desktop scale first: failure handling, large folders, incremental cost.' },
  ]
  const angles = scout.complexity === 'large' ? ANGLES : ANGLES.slice(0, 2)
  const proposals = (await parallel(angles.map(a => () =>
    agent(
      `${ctx}\n\nScout report: ${JSON.stringify(scout)}\n\nPropose an implementation from this angle: ${a.angle}\nRead the code you need. Do not edit files.`,
      { label: `design:${a.key}`, phase: 'Design', schema: PROPOSAL },
    ).then(p => (p ? { ...p, angle: a.key } : null)),
  ))).filter(Boolean)

  if (proposals.length > 1) {
    design = await agent(
      `${ctx}\n\nJudge these proposals against the project rules, then write the final plan: the winner plus any ideas worth grafting from the others. Index proposals from 0.\n\n${JSON.stringify(proposals, null, 2)}`,
      { label: 'design:judge', phase: 'Design', schema: JUDGE },
    )
    approach = design ? design.finalPlan : proposals[0].approach
  } else if (proposals.length === 1) {
    approach = proposals[0].approach
  }
  log(`Design: ${design ? `chose ${proposals[design.winner]?.angle ?? design.winner}` : 'single proposal used'}`)
}

// ---------------------------------------------------------------------------
// Build
// ---------------------------------------------------------------------------
phase('Build')
const build = await agent(
  `${ctx}\n\nScout report: ${JSON.stringify(scout)}\n\nApproach to implement:\n${approach}\n\nImplement the task with tests. Run the checks and fix any failure you caused. Do not commit. Draft a commit message (subject under 72 characters, body explaining why).`,
  { label: 'implement', phase: 'Build', schema: BUILD },
)
if (!build) throw new Error('Build agent failed; inspect the working tree before rerunning')
log(`Build: ${build.filesChanged.length} files changed, ${build.testsAdded.length} tests added`)

// ---------------------------------------------------------------------------
// Review and fix loop
// ---------------------------------------------------------------------------
const runChecks = label => agent(
  `${ctx}\n\nRun the project checks as rule 6 describes and report each failing command with the relevant excerpt. Leave out failures that also occur on the base commit (check with git stash or a clean worktree when unsure), and set allPassed from the rest. Auto-formatting by the hooks is fine; do not change code otherwise.`,
  { label, phase: 'Review', schema: CHECKS },
)

// One reviewer per lens, then, for medium and large tasks, one skeptic per lens
// that tries to refute that lens's findings. Small tasks skip the skeptic to
// save cost: their findings go straight to the fixer. Pipelined, so a lens
// verifies as soon as its review is done.
const reviewLenses = (lenses, round) => pipeline(
  lenses,
  l => agent(
    `${ctx}\n\nReview the uncommitted changes (git diff, plus new files from git status) through one lens only.\nLens: ${l.prompt}\nReport only concrete problems with a failure scenario. An empty list is a good answer. Do not edit files.`,
    { label: `review:${l.key}:r${round}`, phase: 'Review', schema: FINDINGS },
  ),
  (r, l) => {
    if (!r || r.findings.length === 0) return []
    if (scout.complexity === 'small') return r.findings.map(f => ({ ...f, lens: l.key, unverified: true }))
    return agent(
      `${ctx}\n\nTry to refute each finding below by reading the code. Mark real=true only when you can confirm the failure from the code; if uncertain, real=false. Index findings from 0.\n\n${JSON.stringify(r.findings, null, 2)}`,
      { label: `verify:${l.key}:r${round}`, phase: 'Review', schema: VERDICTS },
    ).then(v => {
      if (!v) return r.findings.map(f => ({ ...f, lens: l.key, unverified: true }))
      const real = new Set(v.verdicts.filter(x => x.real).map(x => x.index))
      const dropped = r.findings.length - real.size
      if (dropped > 0) log(`${l.key}: ${dropped} finding(s) refuted`)
      return r.findings.filter((_, i) => real.has(i)).map(f => ({ ...f, lens: l.key }))
    })
  },
)

let lenses = scout.complexity === 'large' ? LENSES : LENSES.slice(0, 4)
let round = 0
let confirmed = []
let checks = null
while (true) {
  round++
  phase('Review')
  const [c, perLens] = await parallel([
    () => runChecks(`checks:r${round}`),
    () => reviewLenses(lenses, round),
  ])
  checks = c
  confirmed = (perLens || []).filter(Boolean).flat()
  const failing = checks ? !checks.allPassed : true
  log(`Round ${round}: ${confirmed.length} confirmed finding(s); checks ${failing ? 'failing' : 'passing'}`)

  if (!failing && confirmed.length === 0) break
  if (round >= MAX_ROUNDS) {
    log(`Stopped after ${MAX_ROUNDS} rounds with ${confirmed.length} finding(s) and checks ${failing ? 'failing' : 'passing'}; returned as unresolved`)
    break
  }

  phase('Fix')
  await agent(
    `${ctx}\n\nFix these review findings and failing checks in the working tree. A finding marked unverified has not been checked by a skeptic: confirm it against the code first, and skip it if it is wrong, saying why. Change only what they require, keep the project rules, and run the checks again when done. Do not commit.\n\nFindings:\n${JSON.stringify(confirmed, null, 2)}\n\nFailing checks:\n${JSON.stringify(checks ? checks.failures : 'checks agent failed to report', null, 2)}`,
    { label: `fix:r${round}`, phase: 'Fix' },
  )
  // Re-review with correctness plus every lens that had a confirmed finding.
  const hit = new Set(confirmed.map(f => f.lens))
  lenses = LENSES.filter(l => l.key === 'correctness' || hit.has(l.key))
}

// ---------------------------------------------------------------------------
// Phase gate
// ---------------------------------------------------------------------------
let gate = null
if (GATE) {
  phase('Gate')
  gate = await agent(
    `${ctx}\n\nCheck this phase exit gate by running the CLI (including the eval command if it exists) against the test corpus or fixtures in the repository. Report what you ran and what it printed. Do not edit files.\n\nGate: ${GATE}`,
    { label: 'gate', phase: 'Gate', schema: GATE_RESULT },
  )
}

return {
  task: TASK,
  phase: PLAN_PHASE,
  repoState: scout.repoState,
  complexity: scout.complexity,
  approach,
  design: design ? { rationale: design.rationale, graftedIdeas: design.graftedIdeas } : null,
  build,
  rounds: round,
  checksPassing: checks ? checks.allPassed : false,
  checkFailures: checks ? checks.failures : [],
  unresolvedFindings: confirmed,
  gate,
}
