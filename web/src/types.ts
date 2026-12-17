export type MessageRole = 'user' | 'assistant'
export type MessageStatus = 'complete' | 'streaming' | 'error' | 'stopped'

export interface ApprovalRequest {
  id: string
  name: string
  serverLabel?: string
  arguments?: unknown
}

export interface ChatMessage {
  id: string
  role: MessageRole
  content: string
  createdAt: string
  status: MessageStatus
  approvalRequest?: ApprovalRequest
  approvalDecision?: boolean
}

export interface Conversation {
  id: string
  title: string
  messages: ChatMessage[]
  previousResponseId?: string
  createdAt: string
  updatedAt: string
}

export interface ChatStore {
  clientId: string
  activeConversationId: string
  conversations: Conversation[]
}

export interface ChatConfig {
  agentName: string
  mode: 'foundry' | 'mock'
  publicDemo: boolean
}

export interface ChatMetadata {
  responseId?: string
  outputText?: string
  usage?: Record<string, unknown>
  completed?: boolean
}
