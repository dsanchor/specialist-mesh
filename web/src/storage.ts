import type { ChatStore, Conversation } from './types'

const STORAGE_KEY = 'specialist-mesh-chat-v1'
const MAX_CONVERSATIONS = 20

export function createConversation(): Conversation {
  const now = new Date().toISOString()
  return {
    id: crypto.randomUUID(),
    title: 'Nueva conversación',
    messages: [],
    createdAt: now,
    updatedAt: now,
  }
}

export function createChatStore(): ChatStore {
  const conversation = createConversation()
  return {
    clientId: crypto.randomUUID(),
    activeConversationId: conversation.id,
    conversations: [conversation],
  }
}

export function loadChatStore(): ChatStore {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) {
      return createChatStore()
    }
    const parsed = JSON.parse(raw) as Partial<ChatStore>
    if (
      typeof parsed.clientId !== 'string' ||
      typeof parsed.activeConversationId !== 'string' ||
      !Array.isArray(parsed.conversations) ||
      parsed.conversations.length === 0
    ) {
      return createChatStore()
    }
    const conversations = (parsed.conversations.slice(0, MAX_CONVERSATIONS) as Conversation[])
      .map((conversation) => ({
        ...conversation,
        messages: conversation.messages.map((message) => ({
          ...message,
          content:
            message.role === 'assistant'
              ? deduplicateStoredContent(message.content)
              : message.content,
        })),
      }))
    const activeConversationId = conversations.some(
      ({ id }) => id === parsed.activeConversationId,
    )
      ? parsed.activeConversationId
      : conversations[0].id
    return {
      clientId: parsed.clientId,
      activeConversationId,
      conversations,
    }
  } catch {
    return createChatStore()
  }
}

export function deduplicateStoredContent(content: string) {
  if (content.length < 64 || content.length % 2 !== 0) {
    return content
  }
  const midpoint = content.length / 2
  return content.slice(0, midpoint) === content.slice(midpoint)
    ? content.slice(0, midpoint)
    : content
}

export function saveChatStore(store: ChatStore) {
  try {
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        ...store,
        conversations: store.conversations.slice(0, MAX_CONVERSATIONS),
      }),
    )
  } catch {
    // The app remains usable when browser storage is unavailable.
  }
}

export function titleFromMessage(message: string) {
  const normalized = message.replace(/\s+/g, ' ').trim()
  return normalized.length > 42 ? `${normalized.slice(0, 42).trim()}…` : normalized
}

export function relativeTime(value: string) {
  const elapsed = Date.now() - new Date(value).getTime()
  if (elapsed < 60_000) return 'Ahora'
  if (elapsed < 3_600_000) return `Hace ${Math.floor(elapsed / 60_000)} min`
  if (elapsed < 86_400_000) return `Hace ${Math.floor(elapsed / 3_600_000)} h`
  return new Intl.DateTimeFormat(undefined, {
    day: 'numeric',
    month: 'short',
  }).format(new Date(value))
}
