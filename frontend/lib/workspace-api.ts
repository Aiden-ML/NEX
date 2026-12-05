/** HTTP contracts for the authenticated workbench. Timestamps on runs and records are Unix seconds. */
export type WorkspaceRecord<Payload> = {
  id: string;
  payload: Payload;
  next_due: number | null;
};

export type WorkspaceRun = {
  id: string;
  message: string;
  status: 'running' | 'succeeded' | 'partial' | 'failed' | 'interrupted';
  error_code: string | null;
  created_at: number;
  finished_at: number | null;
  inherited?: boolean;
  result: {
    response: {
      answer: string;
      evidence: { id: string; title: string; content?: string; source_url: string | null }[];
      trace?: {
        tool_name: string;
        status: string;
        error?: string | null;
        metadata?: Record<string, unknown>;
      }[];
    };
    warnings: string[];
  } | null;
};

export type ServerChat = WorkspaceRecord<{
  title: string;
  branch?: { chat_id: string; through_run_id: string };
}>;
export type ChatAttachment = { id: string; name: string; size_bytes: number };

export const workspacePath = '/v1/workspace';
export const personalSpacePath = `${workspacePath}/personal-space`;
export const chatHistoryChange = 'nex-server-chat-history-change';
export const workspacePageSize = 50;

export const workspaceRunLabels: Record<WorkspaceRun['status'], string> = {
  running: '执行中',
  succeeded: '已完成',
  partial: '部分完成',
  failed: '执行失败',
  interrupted: '执行已中断',
};

/** Build a chat route for the ID assigned by the authenticated server. */
export function serverChatPath(chatId: string) {
  return `${workspacePath}/chats/${encodeURIComponent(chatId)}`;
}

/** Build one offset-paginated workspace request while preserving an existing filter. */
export function workspacePage(path: string, offset: number) {
  return `${path}${path.includes('?') ? '&' : '?'}limit=${workspacePageSize}&offset=${offset}`;
}
