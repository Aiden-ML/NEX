/** Server-owned tool definitions. Credentials are returned only as retained-secret markers. */
type ToolDefinition = {
  id: string;
  name: string;
  description: string;
  scope: 'personal' | 'enterprise';
  enabled: boolean;
  can_manage: boolean;
  recipients: string[];
  revision: number;
};
type McpTool = {
  name: string;
  description?: string;
  inputSchema: Record<string, unknown>;
  annotations?: { readOnlyHint?: boolean };
  requires_write_approval: boolean;
};
export type ConnectedMcp = ToolDefinition & {
  transport: string;
  document?: string;
  discovery: { connected: boolean; tools: McpTool[]; latency_ms: number } | null;
};
export type ConnectedSubagent = ToolDefinition & {
  role_key: string;
  instructions: string;
  model_connection_id: string | null;
  timeout_seconds: number;
  can_run: boolean;
};
export const mcpPath = '/v1/workspace/mcp';
export const subagentsPath = '/v1/workspace/subagents';
