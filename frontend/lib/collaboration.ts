/** Server-owned organization conversation records. Times are Unix seconds. */
export const collaborationPath = '/v1/workspace/collaboration';
export type ConversationMember = {
  id: string;
  username: string;
  role: string;
  name?: string;
  avatar?: string;
  position?: string;
  bio?: string;
};
export type Conversation = {
  id: string;
  name: string;
  kind: 'direct' | 'group';
  status: 'pending' | 'active' | 'declined';
  creator_id: string;
  recipient_id: string | null;
  members: string[];
  created_at: number;
};
export type SharedFile = { id: string; name: string; size_bytes: number; kind: string };
export type SharedEntry = {
  index: number;
  path: string;
  size_bytes: number;
  is_directory: boolean;
};
export type ConversationMessage = {
  id: string;
  author_id: string;
  content: string;
  mentions: string[];
  created_at: number;
  files: SharedFile[];
};
export type MessagePage = { items: ConversationMessage[]; before: number | null };
export const conversationPath = (id: string) =>
  `${collaborationPath}/channels/${encodeURIComponent(id)}`;
