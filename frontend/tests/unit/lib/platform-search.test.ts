import { searchPlatform } from '@/lib/platform-search';
import { createPreviewState } from '@/lib/preview-data';

it('localizes search metadata while preserving resource names, descriptions and file destinations', () => {
  const state = createPreviewState();
  const knowledge = state.resources.find(
    (item) => item.section === 'knowledge' && item.scope === 'enterprise'
  )!;
  knowledge.name = '中文原始名称';
  knowledge.description = '中文说明不能翻译';
  const results = searchPlatform(state, '中文原始名称', {
    translate: (text) => (text === '企业知识库' ? 'Enterprise knowledge base' : text),
  });
  expect(results.find((item) => item.id === `kb:${knowledge.id}`)).toMatchObject({
    title: '中文原始名称',
    detail: 'Enterprise knowledge base · 中文说明不能翻译',
    href: `/workspace/knowledge?resource=${knowledge.id}`,
  });
  expect(searchPlatform(state, '中文原始名称').find((item) => item.kind === '知识库')?.detail).toBe(
    '企业知识库 · 中文说明不能翻译'
  );
});
