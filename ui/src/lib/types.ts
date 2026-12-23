// Wire shapes of the manager API (`manager/wire.py`), plus UI-only form helpers.

export type TaskStatus = 'starting' | 'waiting' | 'running' | 'stopping' | 'stopped' | 'error'

export type StopReason = 'requested' | 'error' | 'dependency' | 'shutdown'

export type Task = {
  process: string
  id: string
  /** `process/id` */
  key: string
  status: TaskStatus
  params: Record<string, unknown>
  /** Attempt number since the last explicit start, from 1 */
  attempt: number
  /** Explicit starts of this key so far, across manager restarts; 0 if never started */
  start: number
  stop_reason: StopReason | null
  error: string | null
  traceback: string | null
  started_at: string | null
  stopped_at: string | null
  /** Stored log rows; only on history rows */
  log_count?: number
  /** Current dashboard States by name; only on live data from the API, never on history rows or feed events */
  states?: Record<string, StateValue>
  /** Tasks each requirement resolves to, from its key on these params; only on live data of processes with requirements */
  targets?: TaskTarget[]
}

/** A task a requirement of another task resolves to. */
export type TaskTarget = {
  /** Requirement name on the dependent, e.g. `om` */
  requirement: string
  /** Id of the required task */
  id: string
  /** `process/id` of the required task */
  key: string
}

/** A dashboard State's current value. */
export type StateValue = {
  /** JSON value (decimals and datetimes as strings); with `truncated`, a cut text preview of its JSON */
  value: unknown
  updated_at: string
  /** The JSON was longer than about 2 KB, so `value` is a cut string */
  truncated: boolean
}

/** One task attempt's dashboard States. */
export type TaskStates = {
  start: number
  attempt: number
  values: Record<string, StateValue>
}

export type LogEntry = {
  /** Store row ID; live websocket entries have 0 */
  id: number
  ts: string
  /** Start that emitted the entry; null for rows stored before starts were numbered */
  start: number | null
  /** Attempt that emitted the entry, 0 before the first one; null for old rows */
  attempt: number | null
  level: string
  logger: string
  msg: string
}

/** One attempt of a task; `(start, attempt)` identifies it. */
export type Attempt = {
  /** Explicit start the attempt belongs to, from 1 */
  start: number
  /** Attempt number within the start, from 1 */
  attempt: number
  started_at: string
  ended_at: string | null
  error: string | null
  traceback: string | null
  /** Stored log rows of this attempt */
  log_count: number
}

export type SchemaVariant = {
  /** `#/$defs/<name>`, a definition in `ProcessSchema.$defs` (e.g. a `MarketSpec`) */
  $ref?: string
  type?: string
  /** A model's name, for a definition */
  title?: string
  description?: string
  format?: string
  /** A regex a string must match */
  pattern?: string
  enum?: unknown[]
  /** Schema of each item of an array */
  items?: SchemaVariant
  /** Schema of each value of an object */
  additionalProperties?: SchemaVariant | boolean
  /** Fields of an object, by name */
  properties?: Record<string, SchemaProperty>
  /** Names of the object's fields that must be given */
  required?: string[]
  /** The one value allowed, e.g. a tagged union's tag (`Literal['market-maker']`) */
  const?: unknown
  /** Alternatives, one of which the value matches: a tagged union of models */
  oneOf?: SchemaVariant[]
  anyOf?: SchemaVariant[]
  /** For a tagged union: the property naming the variant, and the variant of each value */
  discriminator?: { propertyName: string, mapping?: Record<string, string> }
}

export type SchemaProperty = SchemaVariant & {
  default?: unknown
}

export type ProcessSchema = {
  type?: string
  /** Definitions `$ref`s point to, by name */
  $defs?: Record<string, SchemaVariant>
  properties?: Record<string, SchemaProperty>
  required?: string[]
}

export type RestartLimit = {
  max_restarts: number
  /** Rolling window in seconds */
  within: number
}

export type RestartPolicy = {
  on: 'never' | 'error' | 'always'
  delay: number
  max_attempts: number | null
  limit: RestartLimit | null
  /** Factor applied to `delay` per consecutive restart; 1 keeps it constant */
  backoff: number
  /** Cap on the backed-off delay, in seconds */
  max_delay: number | null
  /** Seconds an attempt must run for the backoff to reset */
  reset_after: number
}

export type Requirement = {
  /** Attribute name on the dependent */
  name: string
  /** Name of the required process */
  process: string
  /** Declared with `Handle.require_all`: one task per id its key function returns */
  all: boolean
}

export type StateMember = {
  name: string
  /** Shown live in the dashboard */
  ui: boolean
  /** Computed from other States of the process */
  derived: boolean
}

export type Process = {
  name: string
  description: string | null
  schema: ProcessSchema
  restart: RestartPolicy
  class_name: string
  module: string
  requirements: Requirement[]
  states: StateMember[]
  streams: string[]
  rpcs: string[]
  /** Plug-in metric names; absent from older managers */
  metrics?: string[]
  /** The process's node of the graph JSON, read from its class (docs: reference/cli.md#the-graph-json) */
  declaration: ProcessDecl
}

export type Health = {
  status: 'ok'
  processes: string[]
  /** Number of active tasks */
  tasks: number
  /** Present (true) only on a manager over the simulated venue (`tn engine sim`), whose `/api/sim` routes are mounted */
  sim?: boolean
} | {
  status: 'offline' | 'unknown'
  /** What the engine said, when it answers with errors instead of not at all */
  fault?: string
}

export type ControlActionKind = 'start' | 'auto-start' | 'stop' | 'auto-stop' | 'restart'

export type ControlAction = {
  action: ControlActionKind
  key: string
  /** A task key, `api`, `cli`, `ui`, `config` or `runtime` */
  actor: string
  /** For a cascaded stop, the required task whose stop caused it */
  cause: string | null
  ts: string
}

/** Params the market picker edits: an ID up to its `stop`, or a `MarketSpec`. */
export type MarketFieldType = 'account' | 'exchange' | 'market' | 'market-spec'

export type FieldType = 'string' | 'number' | 'integer' | 'boolean' | 'array' | 'object' | 'enum' | 'asset' | MarketFieldType

export type FormField = {
  key: string
  title: string
  description?: string
  type: FieldType
  /** For an `array` or `object` of market params: the type of each item or value */
  item?: MarketFieldType
  /** For an `object` with fixed fields (a nested model): its fields; for an `array` of objects: each item's */
  fields?: FormField[]
  /** For an `array` of objects: the name of each item's model, e.g. `ListenMarket` */
  itemTitle?: string
  /** For an `object` that is one of several models told apart by a tag (a tagged union): its variants; for an `array` of them: each item's */
  union?: FormUnion
  /** A decimal (number or string in the schema): edited and sent as a string, so it keeps its digits */
  decimal?: boolean
  /** Edited as JSON: a free dict, or a list of plain values */
  json?: boolean
  /** What a text value looks like: the schema's `pattern` or `format` */
  hint?: string
  enum: unknown[]
  default: unknown
  required: boolean
}

/** Models told apart by the value of one property, their tag: `process` in `MarketMaker | SpreadMaker`. */
export type FormUnion = {
  /** The tag's key, e.g. `process`; it is sent in every item */
  tag: string
  variants: FormVariant[]
}

export type FormVariant = {
  /** The tag's value, e.g. `market-maker` */
  value: string
  /** The model's name, e.g. `MarketMaker` */
  title: string
  description?: string
  /** The model's fields but the tag */
  fields: FormField[]
  /**
   * Where pydantic puts the variant in an issue's `loc`, after the object's own path: the tag's
   * value for a discriminated union (`['makers', 0, 'market-maker', 'market']`), else the model's name.
   */
  loc: string
}

// ── process graph (docs: reference/cli.md#the-graph-json, `analysis/wire.py`) ───────────────────────

/** `tn engine graph`: every process class of a configuration; edges are their `requires`. */
export type ProcessGraph = {
  version: 3
  processes: ProcessDecl[]
}

export type ProcessDecl = {
  /** Task process name, e.g. `orders` */
  name: string
  /** Class name, e.g. `Orders` */
  type: string
  /** Python source file relative to the config's directory; null outside it (`target` locates it) */
  file: string | null
  /** Line of the `class` statement; 0 when the source is unavailable */
  line: number
  /** Class docstring */
  doc: string | null
  /** Loader target, `module:Class` */
  target: string
  /** `task_id()`'s returned expression, e.g. `self.params.market.market`; null when any id goes */
  id: string | null
  /** The restart policy's fields */
  restart: RestartPolicy
  /** `setup()`'s docstring; null when not overridden */
  setup: string | null
  /** `shutdown()`'s docstring; null when not overridden */
  shutdown: string | null
  /** Process names in this one's colocation group, itself excluded */
  colocation: string[]
  params: ParamDecl[]
  requires: RequireDecl[]
  /** States, then Derived values */
  states: StateDecl[]
  streams: MemberDecl[]
  rpcs: RpcDecl[]
  loops: LoopDecl[]
  handlers: HandlerDecl[]
  /** Plug-in metrics; absent from older managers */
  metrics?: MetricDecl[]
}

/** A Counter, Gauge or Histogram declared on a process class. */
export type MetricDecl = {
  name: string
  /** Stored metric id, `<process>:<name>` */
  id: string
  line: number
  kind: 'counter' | 'gauge' | 'histogram'
  unit: 's' | 'bps' | 'usd' | 'ratio' | 'count' | 'bytes' | 'units' | 'bool'
  /** Subset of account, venue, market; the task is implicit */
  labels: ('account' | 'venue' | 'market')[]
  explain: {
    /** `Explain.text`, else the attribute docstring */
    text: string | null
    formula: string | null
    example: number | null
    diagram: { template: string, bindings: Record<string, string> } | null
  }
  bands: { on: 'last' | 'mean' | 'max' | 'rate' | 'p50' | 'p90' | 'p99', warn: number, bad: number, worse: 'higher' | 'lower' } | null
  /** `[lo, hi]` of a linear histogram */
  range: [number, number] | null
  def_hash: string
}

export type ParamDecl = {
  name: string
  /** Annotation text, e.g. `list[MarketSpec]`; a `TaskOf` field shows the process type */
  type: string
  /** JSON schema of the field */
  schema: Record<string, unknown>
  required: boolean
  /** JSON value; absent when required */
  default?: unknown
  /** `TaskOf` fields: the target process name */
  process?: string
  /** The field's docstring */
  doc: string | null
}

export type RequireDecl = {
  /** Attribute name on the dependent, e.g. `om` */
  name: string
  line: number
  /** Required process name, e.g. `orders` */
  process: string
  /** Required class name, e.g. `Orders` */
  type: string
  /** `require_all`: one task per id the key method returns */
  all: boolean
  optional: boolean
  colocate: boolean
  /** The `when` State's name, e.g. `ready`, or a predicate's source */
  when: string | null
  when_kind: 'state' | 'predicate' | null
  /** The key method's returned expression, or its whole body */
  key: string
  /** Declared RPC calls: the handle admits only those; null when calls aren't checked */
  calls: string[] | null
  /** Declared reads (States, Derived values and Streams); null when reads aren't checked */
  reads: string[] | null
  /** The key method's docstring */
  doc: string | null
}

export type MemberDecl = {
  name: string
  line: number
  type: string
  doc: string | null
}

export type StateDecl = MemberDecl & {
  /** JSON value, or the constructor's source (`Sizes()`); null for a Derived value */
  default: unknown
  ui: boolean
  /** Present and true for a Derived value */
  derived?: boolean
}

export type ArgDecl = {
  name: string
  type: string
  /** Keyword-only */
  keyword: boolean
  default?: unknown
}

export type RpcDecl = {
  name: string
  line: number
  args: ArgDecl[]
  returns: string | null
  /** Seconds */
  timeout: number
  doc: string | null
}

/** A requirement's member: `router.liquidity`. */
export type SourceDecl = {
  require: string
  member: string
}

export type LoopDecl = {
  name: string
  line: number
  /** Seconds, or the expression an `every` function computes: `self.params.tick` */
  every: number | string | null
  wake: SourceDecl[]
  doc: string | null
}

export type HandlerDecl = {
  /** The method, e.g. `record_fill` */
  name: string
  source: SourceDecl
  line: number
  /** `require_all`: called per entry */
  all: boolean
  kind: 'state' | 'stream'
  queue?: number
  overflow?: 'fail' | 'latest'
  doc: string | null
}

// ── stacks (`stacks/model.py`, `manager/stack_wire.py`) ─────────────────────────

/**
 * - `paused`: paused on purpose: every task of it stopped; none is expected to run
 * - `detached`: someone took over a task by hand (stop, restart with other params, start while
 *   paused); the engine leaves the stack alone until it is applied again
 */
export type StackStatus = 'applying' | 'applied' | 'drifted' | 'paused' | 'detached' | 'failed' | 'deleting'

/** A task a stack declares; its key is `process/id`. */
export type DesiredTask = {
  process: string
  id: string
  /** Stored normalized: the process's defaults filled in */
  params: Record<string, unknown>
}

export type StackSpec = {
  name: string
  /** The last expanded tasks of a class stack */
  tasks: DesiredTask[]
  /** A class stack's kind; null for a plain stack */
  kind: string | null
  /** A class stack's params, stored as sent */
  params: Record<string, unknown> | null
  owner: string | null
  labels: Record<string, string>
  description: string | null
}

/** A field that differs: `before` is what runs (or ran), `after` what the stack declares. */
export type FieldDiff = Record<string, { before: unknown, after: unknown }>

export type DriftKind = 'missing' | 'stopped' | 'failed' | 'params' | 'running'

/** One way a stack's task isn't as declared. */
export type Drift = {
  /** `process/id` */
  key: string
  kind: DriftKind
  message: string
  diff: FieldDiff
}

/** A task that exists right now, as the stack sees it. */
export type LiveTask = {
  process: string
  id: string
  params: Record<string, unknown>
  status: TaskStatus
  /** The stack that owns it, or null when unmanaged */
  stack: string | null
}

export type StackState = {
  spec: StackSpec
  status: StackStatus
  /** Why it is paused, detached or failed: `paused by ops`, `maker/sol stopped by ops` */
  reason: string | null
  drift: Drift[]
  live: LiveTask[]
  updated_at: string
  applied_at: string | null
  applied_by: string | null
}

export type StepAction = 'create' | 'restart' | 'stop' | 'unchanged'

export type PlanStep = {
  action: StepAction
  process: string
  id: string
  key: string
  /** Start layer: requirements start first; -1 for stops */
  layer: number
  /** Declared params; null for a stop */
  params: Record<string, unknown> | null
  /** Params of the active task; null when there is none */
  live_params: Record<string, unknown> | null
  /** For a restart, the fields that change */
  diff: FieldDiff
  /** Active tasks that require this one: a restart interrupts them, a stop stops them */
  disrupts: string[]
  /** An unmanaged task the stack takes over as it is */
  adopt: boolean
}

/** Something the engine says about a plan: an error blocks applying it, a warning doesn't. */
export type Finding = {
  /** e.g. `engine.invalid-params` */
  id: string
  message: string
  data: Record<string, unknown>
  /** The same as the list it is in: `errors` or `warnings` */
  level: 'error' | 'warning'
}

/** A registered stack kind, from `GET /api/stack-kinds`. */
export type StackKind = {
  /** e.g. `market-group` */
  kind: string
  /** The class's docstring */
  doc: string | null
  /** The params model's JSON schema */
  schema: ProcessSchema
}

export type Plan = {
  stack: string
  /** Confirming sends it back: the engine applies only this exact plan */
  token: string
  steps: PlanStep[]
  /** What prevents applying the plan; a plan with any is blocked */
  errors: Finding[]
  /** What to know before applying it */
  warnings: Finding[]
  /** A delete (or release) plan */
  delete: boolean
  /** A pause plan: stops every task of the stack, dependents first */
  pause: boolean
}

export type StepOutcome = {
  key: string
  action: StepAction
  outcome: 'done' | 'failed' | 'skipped'
  error: string | null
}

export type ApplyResult = {
  ok: boolean
  steps: StepOutcome[]
  reason: string | null
}

export type PlanResponse = {
  plan: Plan
  /** Present once applied */
  result?: ApplyResult
  /** The stack after applying; absent once deleted */
  stack?: StackState
}

/** `detach`: a task was taken over by hand (no plan); a `pause` without a plan is from an older engine */
export type AuditAction = 'apply' | 'delete' | 'pause' | 'resume' | 'reapply' | 'detach'

export type AuditEntry = {
  stack: string
  ts: string
  actor: string
  action: AuditAction
  plan: Plan | null
  result: ApplyResult | null
  note: string | null
}

/** One direct action on a task, from `GET /api/task/{process}/{id}/audit`. */
export type TaskAuditEntry = {
  ts: string
  process: string
  id: string
  action: 'start' | 'restart' | 'stop'
  /** Who the caller said it is: `cli`, `ui`, a name */
  actor: string
  /** The caller's identity as a front door verified it; null for a local caller */
  door: string | null
  /** A start's or restart's params (null keeps the current ones), a stop's `purge` */
  params: Record<string, unknown> | null
  /** `pending` until the action ends */
  outcome: 'pending' | 'done' | 'refused'
  /** Why it was refused, if it was */
  error: string | null
}

/** One entry of the engine's stored history (`GET /api/audit`): a stack's has `stack`, a task's `process` and `id`. */
export type StoredAction = AuditEntry | TaskAuditEntry

/** Body of `PUT /api/stacks/{name}`: `tasks`, or for a class stack `kind` and `params`. */
export type StackReq = {
  tasks?: DesiredTask[]
  kind?: string
  params?: Record<string, unknown>
  owner?: string | null
  labels?: Record<string, string>
  description?: string | null
}
