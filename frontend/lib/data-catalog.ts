/** Body-free data catalog and access contracts from the data platform API. */
export type DataAccessRole = 'reader' | 'editor' | 'manager';
export type CatalogJob = { id: string; status: string; attempt: number; error?: string | null };
export type CatalogVersion = {
  id: string;
  name: string;
  source_id: string;
  version: number;
  status: string;
  quality_status: string | null;
  job: CatalogJob | null;
  can_edit?: boolean;
};
export const dataStatus: Record<string, string> = {
  draft: '待处理',
  published: '已发布',
  deleted: '已删除',
  queued: '待执行',
  running: '执行中',
  succeeded: '成功',
  failed: '失败',
  cancelled: '已取消',
  passed: '通过',
  indexed: '已索引',
};
