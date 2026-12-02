export interface UserScope {
  readonly hostId: string;
  readonly workspaceId: string | null;
  readonly sessionId: null;
}

export interface AgentScope {
  readonly hostId: string;
  readonly workspaceId: string;
  readonly sessionId: string;
}

export interface UserTodoRef extends UserScope {
  readonly namespace: 'user';
  readonly id: string;
}

export interface AgentTaskRef extends AgentScope {
  readonly namespace: 'agent';
  /** Persisted local snapshot identity; survives reopening, never snapshot deletion. */
  readonly snapshotId: string;
  /** Native projection observation watermark, not a fabricated stable task ID. */
  readonly asOfSeq: number;
  readonly index: number;
}

export interface UserTodo extends UserTodoRef {
  readonly text: string;
  readonly done: boolean;
  readonly createdAt: number;
  readonly updatedAt: number;
  readonly revision: number;
}

/** Native @deepseek-ai/dsh-tool-todo@0.2.2-rc.1/types TodoItem shape. */
export interface AgentTodo {
  readonly content: string;
  readonly status: 'pending' | 'in_progress' | 'completed';
}

/** A local copy of the native sessionProjections.snapshot(session, ['todos']) result. */
export interface AgentProjection {
  readonly asOfSeq: number;
  readonly values: { readonly todos?: readonly AgentTodo[] | null };
}

export interface AgentSnapshot extends AgentScope {
  readonly namespace: 'agent';
  /** Local incarnation ID, separate from the native projection's event watermark. */
  readonly snapshotId: string;
  readonly asOfSeq: number;
  readonly todos: readonly AgentTodo[] | null;
}

export interface TodoLink {
  readonly user: UserTodoRef;
  readonly agent: AgentTaskRef;
}

export interface ImportResult {
  readonly imported: readonly UserTodoRef[];
  /** Includes deliberately deleted items; repeating migration does not resurrect them. */
  readonly skipped: readonly UserTodoRef[];
}

export interface Config {
  /** Dedicated single-host directory; defaults to DSH_HOME/gxde/todo via dsh-home-paths. */
  readonly dataDir?: string;
  /** Native DSH host identity; defaults to the shared GXDE local host-id. */
  readonly nativeHostId?: string;
}
