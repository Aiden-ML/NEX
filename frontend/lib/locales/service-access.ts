/** Enterprise service permissions in role rules and individual overrides. User service names remain unchanged. */
export const serviceAccessEnglish: Record<string, string> = {
  模型服务: 'Model services',
  'MCP 服务': 'MCP services',
  'Subagent 服务': 'Subagent services',
  搜索引擎服务: 'Search engine services',
  未加载的企业服务: 'Enterprise service not loaded',
  '请等待企业服务和数据资源加载完成后保存。':
    'Wait for enterprise services and data resources to finish loading before saving.',
  企业服务权限: 'Enterprise service access',
  数据资源权限: 'Data resource access',
  '正在读取企业服务权限…': 'Loading enterprise service permissions…',
  '（服务已停用）': '(service disabled)',
  '暂无企业服务。个人服务不参与岗位授权。':
    'No enterprise services are available. Personal services are excluded from role rules.',
  数据资源与服务权限: 'Data resource and service access',
  '服务拒绝优先于单独允许、岗位规则和已有下发。继承后沿用岗位与已有下发；停用服务仍不可调用。':
    'A service denial takes precedence over individual grants, role rules and existing assignments. Inherit uses role rules and existing assignments. Disabled services remain unavailable.',
  '{name} 的服务权限': 'Service access for {name}',
  继承岗位及已有下发: 'Inherit role rules and existing assignments',
  单独允许调用: 'Allow service use',
  拒绝调用服务: 'Deny service use',
  '成员服务授权已保存并立即生效。': 'Member service permissions saved and applied immediately.',
  保存服务授权: 'Save service permissions',
};
