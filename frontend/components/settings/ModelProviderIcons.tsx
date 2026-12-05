'use client';

export type ModelProviderId =
  | 'deepseek'
  | 'glm'
  | 'kimi'
  | 'mimo'
  | 'minimax'
  | 'anthropic'
  | 'google'
  | 'openai'
  | 'custom';

export type ModelProviderMeta = {
  id: ModelProviderId;
  name: string;
  region: '国内模型' | '国外模型' | '自定义';
  endpoint: string;
  models: string[];
};

/** Sorted alphabetically within Domestic (国内模型) and International (国外模型), plus Custom. */
export const MODEL_PROVIDERS: ModelProviderMeta[] = [
  {
    id: 'deepseek',
    name: 'DeepSeek',
    region: '国内模型',
    endpoint: 'https://api.deepseek.com/v1',
    models: ['deepseek-chat', 'deepseek-reasoner', 'deepseek-v3.2'],
  },
  {
    id: 'glm',
    name: 'GLM (智谱开放平台)',
    region: '国内模型',
    endpoint: 'https://open.bigmodel.cn/api/paas/v4',
    models: ['glm-4.5', 'glm-4.5-air', 'glm-4-plus', 'glm-z1-preview'],
  },
  {
    id: 'kimi',
    name: 'KIMI',
    region: '国内模型',
    endpoint: 'https://api.moonshot.cn/v1',
    models: ['kimi-k2-0711-preview', 'kimi-k2-thinking', 'moonshot-v1-128k'],
  },
  {
    id: 'mimo',
    name: 'MIMO',
    region: '国内模型',
    endpoint: 'https://api.xiaomimimo.com/v1',
    models: ['mimo-v2-flash', 'mimo-v2-pro', 'mimo-vl-7b'],
  },
  {
    id: 'minimax',
    name: 'MiniMax',
    region: '国内模型',
    endpoint: 'https://api.minimax.chat/v1',
    models: ['MiniMax-M1', 'MiniMax-Text-01', 'MiniMax-M1-80k'],
  },
  {
    id: 'anthropic',
    name: 'Anthropic',
    region: '国外模型',
    endpoint: 'https://api.anthropic.com/v1',
    models: ['claude-sonnet-4-5', 'claude-opus-4-1', 'claude-haiku-4-5'],
  },
  {
    id: 'google',
    name: 'Google',
    region: '国外模型',
    endpoint: 'https://generativelanguage.googleapis.com/v1beta/openai',
    models: ['gemini-2.5-pro', 'gemini-2.5-flash', 'gemini-2.5-flash-lite'],
  },
  {
    id: 'openai',
    name: 'OpenAI',
    region: '国外模型',
    endpoint: 'https://api.openai.com/v1',
    models: ['gpt-4.1', 'gpt-4o', 'o3', 'o4-mini'],
  },
  {
    id: 'custom',
    name: '自定义',
    region: '自定义',
    endpoint: '',
    models: [],
  },
];

export function findProvider(id?: string): ModelProviderMeta {
  return (
    MODEL_PROVIDERS.find((p) => p.id === id) ?? MODEL_PROVIDERS.find((p) => p.id === 'custom')!
  );
}

/** Crisp inline SVG icons for each model provider (no emojis). */
export function ProviderIcon({ id, size = 16 }: { id: string; size?: number }) {
  switch (id) {
    case 'deepseek':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
          <path
            d="M4.5 14.5c1.8 3.2 5.4 4.8 9.2 3.8 3.6-1 6-4.2 5.8-7.6-.2-2.3-1.6-4.2-3.7-5-1.1 1.6-3.1 2.2-5 1.8-2.2-.5-4.3.7-5.1 2.8-.6-1.1-1.6-1.8-2.7-1.9.3 2 .9 4.2 1.5 6.1Z"
            fill="#4D6BFE"
          />
          <circle cx="14.5" cy="11.2" r="1.2" fill="#fff" />
        </svg>
      );
    case 'glm':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
          <path
            d="M5 6h14l-9.5 12H19M5 18h5.5"
            stroke="currentColor"
            strokeWidth="2.3"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );
    case 'kimi':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
          <rect
            x="3"
            y="3"
            width="18"
            height="18"
            rx="4.5"
            fill="currentColor"
            fillOpacity="0.14"
          />
          <path
            d="M8.5 7.5v9M8.5 12l6-4.5M10.8 10.6l4.2 5.9"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <circle cx="16.8" cy="7.5" r="1.4" fill="#3B82F6" />
        </svg>
      );
    case 'mimo':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
          <rect x="3" y="3" width="18" height="18" rx="5" fill="#FF6900" />
          <path
            d="M7.5 16V9.2c0-.7.5-1.2 1.2-1.2h3.1c1.1 0 1.9.8 1.9 1.9V16M10.6 16v-4.5M16.5 8v8"
            stroke="#fff"
            strokeWidth="1.9"
            strokeLinecap="round"
          />
        </svg>
      );
    case 'minimax':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
          <path
            d="M4 13v-2M7 16V8M10 14.5v-5M13 18V6M16 15V9M19 13.5v-3"
            stroke="currentColor"
            strokeWidth="1.9"
            strokeLinecap="round"
          />
        </svg>
      );
    case 'anthropic':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
          <path
            d="M14.2 5.5 19.5 18.5h-2.7l-1.3-3.4h-4.9l-1.3 3.4H6.6L11.9 5.5h2.3Zm-1.1 3.3-1.7 4.4h3.4l-1.7-4.4Z"
            fill="currentColor"
          />
        </svg>
      );
    case 'google':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
          <path
            d="M12 3.5c.8 4.4 4.1 7.7 8.5 8.5-4.4.8-7.7 4.1-8.5 8.5-.8-4.4-4.1-7.7-8.5-8.5 4.4-.8 7.7-4.1 8.5-8.5Z"
            fill="#4285F4"
          />
        </svg>
      );
    case 'openai':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
          <circle cx="12" cy="12" r="7.5" stroke="currentColor" strokeWidth="1.8" />
          <path
            d="M12 4.5v15M5.5 8.25l13 7.5M18.5 8.25l-13 7.5"
            stroke="currentColor"
            strokeWidth="1.4"
            strokeLinecap="round"
          />
        </svg>
      );
    default:
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
          <path
            d="M12 4.2 14.3 9.7 19.8 12l-5.5 2.3L12 19.8l-2.3-5.5L4.2 12l5.5-2.3L12 4.2Z"
            stroke="currentColor"
            strokeWidth="1.7"
            strokeLinejoin="round"
          />
        </svg>
      );
  }
}
