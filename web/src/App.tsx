import {
  ArrowUp,
  Bot,
  Check,
  Copy,
  FileSearch,
  Menu,
  MessageCircleMore,
  Plus,
  RefreshCw,
  ShieldCheck,
  Square,
  Trash2,
  WalletCards,
  X,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

import { streamChat, type ChatRequest, warmupConversation } from './chat-api'
import {
  createChatStore,
  createConversation,
  loadChatStore,
  relativeTime,
  saveChatStore,
  titleFromMessage,
} from './storage'
import type {
  ApprovalRequest,
  ChatConfig,
  ChatMessage,
  Conversation,
} from './types'
import './App.css'

const prompts = [
  {
    title: 'Cuenta Aurora',
    text: 'Consulta los requisitos, comisiones y activación de Cuenta Aurora.',
    tone: 'coral',
    icon: WalletCards,
  },
  {
    title: 'KYC de persona física',
    text: 'Resume los pasos y la evidencia del KYC de una persona física.',
    tone: 'forest',
    icon: ShieldCheck,
  },
  {
    title: 'Apertura de cuenta',
    text: '¿Qué documentación, aprobaciones y segregación requiere abrir una cuenta?',
    tone: 'cream',
    icon: FileSearch,
  },
]

const capabilities = [
  {
    label: 'Conocimiento',
    detail: 'Productos, políticas, KYC y KYB',
    icon: FileSearch,
    tone: 'coral',
  },
  {
    label: 'Billing',
    detail: 'Facturas, saldo y movimientos',
    icon: WalletCards,
    tone: 'yellow',
  },
  {
    label: 'Identidad',
    detail: 'Usuarios, roles y permisos',
    icon: ShieldCheck,
    tone: 'mint',
  },
  {
    label: 'Tickets',
    detail: 'Creación y seguimiento en GitHub',
    icon: MessageCircleMore,
    tone: 'peach',
  },
]

type AgentSubmission = Pick<ChatRequest, 'message' | 'approval'>

function LogoMark() {
  return (
    <div className="logo-mark" aria-hidden="true">
      <span />
      <span />
      <span />
    </div>
  )
}

function App() {
  const [store, setStore] = useState(loadChatStore)
  const [input, setInput] = useState('')
  const [isSending, setIsSending] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [copiedMessageId, setCopiedMessageId] = useState<string | null>(null)
  const [config, setConfig] = useState<ChatConfig>({
    agentName: 'specialist-mesh',
    mode: 'mock',
    publicDemo: true,
  })
  const abortRef = useRef<AbortController | null>(null)
  const warmupRequestedRef = useRef(new Set<string>())
  const threadRef = useRef<HTMLDivElement | null>(null)
  const composerRef = useRef<HTMLTextAreaElement | null>(null)

  const activeConversation = useMemo(
    () =>
      store.conversations.find(
        ({ id }) => id === store.activeConversationId,
      ) ?? store.conversations[0],
    [store],
  )

  useEffect(() => {
    saveChatStore(store)
  }, [store])

  useEffect(() => {
    const conversationId = activeConversation.id
    if (
      activeConversation.messages.length > 0 ||
      warmupRequestedRef.current.has(conversationId)
    ) {
      return
    }
    warmupRequestedRef.current.add(conversationId)
    warmupConversation(store.clientId, conversationId).catch(() => {
      // The first chat falls back to the normal cold-start path.
    })
  }, [
    activeConversation.id,
    activeConversation.messages.length,
    store.clientId,
  ])

  useEffect(() => {
    fetch('/api/config')
      .then(async (response) => {
        if (!response.ok) return
        setConfig((await response.json()) as ChatConfig)
      })
      .catch(() => {
        // The UI remains available and reports a demo state until the BFF responds.
      })
  }, [])

  useEffect(() => {
    if (!threadRef.current) return
    if (activeConversation.messages.length === 0) {
      threadRef.current.scrollTo({ top: 0, behavior: 'auto' })
      return
    }
    threadRef.current.scrollTo({
      top: threadRef.current.scrollHeight,
      behavior: isSending ? 'smooth' : 'auto',
    })
  }, [activeConversation.messages, isSending])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        composerRef.current?.focus()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const updateConversation = useCallback(
    (conversationId: string, updater: (conversation: Conversation) => Conversation) => {
      setStore((current) => ({
        ...current,
        conversations: current.conversations.map((conversation) =>
          conversation.id === conversationId ? updater(conversation) : conversation,
        ),
      }))
    },
    [],
  )

  const stopRequest = useCallback(() => {
    abortRef.current?.abort()
    abortRef.current = null
    setIsSending(false)
  }, [])

  const startNewConversation = useCallback(() => {
    stopRequest()
    const conversation = createConversation()
    setStore((current) => ({
      ...current,
      activeConversationId: conversation.id,
      conversations: [conversation, ...current.conversations],
    }))
    setInput('')
    setSidebarOpen(false)
    window.setTimeout(() => composerRef.current?.focus(), 0)
  }, [stopRequest])

  const selectConversation = (conversationId: string) => {
    stopRequest()
    setStore((current) => ({
      ...current,
      activeConversationId: conversationId,
    }))
    setSidebarOpen(false)
  }

  const deleteConversation = (conversationId: string) => {
    stopRequest()
    setStore((current) => {
      const conversations = current.conversations.filter(
        ({ id }) => id !== conversationId,
      )
      if (conversations.length === 0) {
        return createChatStore()
      }
      return {
        ...current,
        activeConversationId:
          current.activeConversationId === conversationId
            ? conversations[0].id
            : current.activeConversationId,
        conversations,
      }
    })
  }

  const invokeAgent = useCallback(
    async (
      submission: AgentSubmission,
      conversationId: string,
      assistantMessageId: string,
    ) => {
      const controller = new AbortController()
      abortRef.current = controller
      setIsSending(true)

      const conversation = store.conversations.find(
        ({ id }) => id === conversationId,
      )
      try {
        await streamChat(
          {
            ...submission,
            clientId: store.clientId,
            conversationId,
            previousResponseId: conversation?.previousResponseId,
          },
          controller.signal,
          {
            onDelta: (delta) => {
              updateConversation(conversationId, (current) => ({
                ...current,
                updatedAt: new Date().toISOString(),
                messages: current.messages.map((item) =>
                  item.id === assistantMessageId
                    ? {
                        ...item,
                        content: item.content + delta,
                        status: 'streaming',
                      }
                    : item,
                ),
              }))
            },
            onMetadata: (metadata) => {
              if (!metadata.responseId) return
              updateConversation(conversationId, (current) => ({
                ...current,
                previousResponseId: metadata.responseId,
              }))
            },
            onApprovalRequest: (approval) => {
              updateConversation(conversationId, (current) => {
                const target = current.messages.find(
                  (item) => item.id === assistantMessageId,
                )
                if (
                  target?.approvalRequest?.id === approval.id
                ) {
                  return current
                }
                if (
                  target?.approvalRequest ||
                  Boolean(target?.content.trim())
                ) {
                  return {
                    ...current,
                    updatedAt: new Date().toISOString(),
                    messages: [
                      ...current.messages,
                      {
                        id: crypto.randomUUID(),
                        role: 'assistant',
                        content: '',
                        createdAt: new Date().toISOString(),
                        status: 'complete',
                        approvalRequest: approval,
                      },
                    ],
                  }
                }
                return {
                  ...current,
                  updatedAt: new Date().toISOString(),
                  messages: current.messages.map((item) =>
                    item.id === assistantMessageId
                      ? {
                          ...item,
                          approvalRequest: approval,
                          status: 'complete',
                        }
                      : item,
                  ),
                }
              })
            },
          },
        )
        updateConversation(conversationId, (current) => ({
          ...current,
          messages: current.messages.map((item) =>
            item.id === assistantMessageId
              ? { ...item, status: 'complete' }
              : item,
          ),
        }))
      } catch (error) {
        const wasAborted = error instanceof DOMException && error.name === 'AbortError'
        updateConversation(conversationId, (current) => ({
          ...current,
          messages: current.messages.map((item) =>
            item.id === assistantMessageId
              ? {
                  ...item,
                  status: wasAborted ? 'stopped' : 'error',
                  content:
                    item.content ||
                    (wasAborted
                      ? 'Respuesta detenida.'
                      : error instanceof Error
                        ? error.message
                        : 'No se pudo completar la respuesta.'),
                }
              : item,
          ),
        }))
      } finally {
        abortRef.current = null
        setIsSending(false)
      }
    },
    [store.clientId, store.conversations, updateConversation],
  )

  const sendMessage = useCallback(
    async (override?: string) => {
      const message = (override ?? input).trim()
      if (!message || isSending) return

      const conversationId = activeConversation.id
      const now = new Date().toISOString()
      const userMessage: ChatMessage = {
        id: crypto.randomUUID(),
        role: 'user',
        content: message,
        createdAt: now,
        status: 'complete',
      }
      const assistantMessage: ChatMessage = {
        id: crypto.randomUUID(),
        role: 'assistant',
        content: '',
        createdAt: now,
        status: 'streaming',
      }

      updateConversation(conversationId, (current) => ({
        ...current,
        title:
          current.messages.length === 0
            ? titleFromMessage(message)
            : current.title,
        updatedAt: now,
        messages: [...current.messages, userMessage, assistantMessage],
      }))
      setInput('')
      await invokeAgent({ message }, conversationId, assistantMessage.id)
    },
    [activeConversation.id, input, invokeAgent, isSending, updateConversation],
  )

  const retryAssistantMessage = async (assistantMessageId: string) => {
    const index = activeConversation.messages.findIndex(
      ({ id }) => id === assistantMessageId,
    )
    const userMessage = [...activeConversation.messages.slice(0, index)]
      .reverse()
      .find(({ role }) => role === 'user')
    if (!userMessage) return

    const replacementId = crypto.randomUUID()
    updateConversation(activeConversation.id, (current) => ({
      ...current,
      messages: current.messages.map((message) =>
        message.id === assistantMessageId
          ? {
              ...message,
              id: replacementId,
              content: '',
              status: 'streaming',
            }
          : message,
      ),
    }))
    await invokeAgent(
      { message: userMessage.content },
      activeConversation.id,
      replacementId,
    )
  }

  const resolveApproval = async (
    message: ChatMessage,
    approved: boolean,
  ) => {
    if (isSending || !message.approvalRequest) return

    const conversationId = activeConversation.id
    const now = new Date().toISOString()
    const decisionMessage: ChatMessage = {
      id: crypto.randomUUID(),
      role: 'user',
      content: approved
        ? 'Aprobación concedida para la operación solicitada.'
        : 'Aprobación denegada para la operación solicitada.',
      createdAt: now,
      status: 'complete',
    }
    const assistantMessage: ChatMessage = {
      id: crypto.randomUUID(),
      role: 'assistant',
      content: '',
      createdAt: now,
      status: 'streaming',
    }
    updateConversation(conversationId, (current) => ({
      ...current,
      updatedAt: now,
      messages: [
        ...current.messages.map((item) =>
          item.id === message.id
            ? { ...item, approvalDecision: approved }
            : item,
        ),
        decisionMessage,
        assistantMessage,
      ],
    }))
    await invokeAgent(
      {
        approval: {
          requestId: message.approvalRequest.id,
          approve: approved,
        },
      },
      conversationId,
      assistantMessage.id,
    )
  }

  const copyMessage = async (message: ChatMessage) => {
    await navigator.clipboard.writeText(message.content)
    setCopiedMessageId(message.id)
    window.setTimeout(() => setCopiedMessageId(null), 1500)
  }

  const onComposerKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      void sendMessage()
    }
  }

  return (
    <div className="app-shell">
      <aside className={`sidebar ${sidebarOpen ? 'sidebar-open' : ''}`}>
        <div className="brand-row">
          <LogoMark />
          <div>
            <strong>Specialist Mesh</strong>
            <span>Soporte financiero</span>
          </div>
          <button
            className="icon-button sidebar-close"
            aria-label="Cerrar navegación"
            onClick={() => setSidebarOpen(false)}
          >
            <X size={18} />
          </button>
        </div>

        <button className="new-chat-button" onClick={startNewConversation}>
          <Plus size={17} />
          Nueva conversación
        </button>

        <div className="conversation-section">
          <div className="section-label">Recientes</div>
          <div className="conversation-list">
            {store.conversations.map((conversation) => (
              <div
                key={conversation.id}
                className={`conversation-item ${
                  conversation.id === activeConversation.id ? 'active' : ''
                }`}
              >
                <button
                  className="conversation-main"
                  onClick={() => selectConversation(conversation.id)}
                >
                  <MessageCircleMore size={15} />
                  <span className="conversation-copy">
                    <strong>{conversation.title}</strong>
                    <small>{relativeTime(conversation.updatedAt)}</small>
                  </span>
                </button>
                <button
                  aria-label={`Eliminar ${conversation.title}`}
                  className="conversation-delete"
                  onClick={(event) => {
                    event.stopPropagation()
                    deleteConversation(conversation.id)
                  }}
                >
                  <Trash2 size={14} />
                </button>
              </div>
            ))}
          </div>
        </div>

        <div className="sidebar-footer">
          <button
            className="text-button"
            onClick={() => {
              localStorage.removeItem('specialist-mesh-chat-v1')
              setStore(createChatStore())
            }}
          >
            Borrar historial local
          </button>
        </div>
      </aside>

      {sidebarOpen && (
        <button
          className="sidebar-backdrop"
          aria-label="Cerrar navegación"
          onClick={() => setSidebarOpen(false)}
        />
      )}

      <main className="workspace">
        <header className="topbar">
          <button
            className="icon-button mobile-menu"
            aria-label="Abrir navegación"
            onClick={() => setSidebarOpen(true)}
          >
            <Menu size={19} />
          </button>
          <div className="breadcrumb">
            <span>Mesh</span>
            <span>/</span>
            <strong>{activeConversation.title}</strong>
          </div>
          <div className="topbar-actions">
            <span className={`status-chip ${config.mode === 'mock' ? 'demo' : ''}`}>
              <span className="status-dot" />
              {config.mode === 'mock' ? 'Local' : 'Conectado'}
            </span>
          </div>
        </header>

        <div className="workspace-grid">
          <section className="chat-column">
            <div className="chat-scroll" ref={threadRef}>
              {activeConversation.messages.length === 0 ? (
                <Welcome onPrompt={sendMessage} />
              ) : (
                <div className="message-list">
                  {activeConversation.messages.map((message) => (
                    <Message
                      key={message.id}
                      message={message}
                      copied={copiedMessageId === message.id}
                      onCopy={() => void copyMessage(message)}
                      onRetry={() => void retryAssistantMessage(message.id)}
                      onApproval={(approved) =>
                        void resolveApproval(message, approved)
                      }
                      approvalBusy={isSending}
                    />
                  ))}
                </div>
              )}
            </div>

            <div className="composer-wrap">
              <div className="composer">
                <textarea
                  ref={composerRef}
                  value={input}
                  rows={1}
                  maxLength={12_000}
                  placeholder="Pregunta por un producto, un proceso KYC o una operación..."
                  aria-label="Mensaje para Specialist Mesh"
                  onChange={(event) => setInput(event.target.value)}
                  onKeyDown={onComposerKeyDown}
                />
                <div className="composer-actions">
                  <span className="composer-hint">
                    <kbd>Enter</kbd> enviar · <kbd>Shift</kbd> nueva línea
                  </span>
                  {isSending ? (
                    <button
                      className="send-button stop"
                      aria-label="Detener respuesta"
                      onClick={stopRequest}
                    >
                      <Square size={16} fill="currentColor" />
                    </button>
                  ) : (
                    <button
                      className="send-button"
                      aria-label="Enviar mensaje"
                      disabled={!input.trim()}
                      onClick={() => void sendMessage()}
                    >
                      <ArrowUp size={18} />
                    </button>
                  )}
                </div>
              </div>
            </div>
          </section>

          <aside className="agent-rail">
            <div className="rail-header">
              <span>Servicio activo</span>
            </div>
            <div className="agent-card">
              <div className="agent-avatar">
                <Bot size={20} />
              </div>
              <div>
                <strong>{config.agentName}</strong>
                <span>Punto de entrada común</span>
              </div>
              <span className="agent-online" aria-label="Disponible" />
            </div>

            <div className="rail-section">
              <div className="section-label">Ámbitos disponibles</div>
              <div className="capability-list">
                {capabilities.map(({ label, detail, icon: Icon, tone }) => (
                  <div className="capability-item" key={label}>
                    <span className={`capability-icon ${tone}`}>
                      <Icon size={16} />
                    </span>
                    <div>
                      <strong>{label}</strong>
                      <span>{detail}</span>
                    </div>
                  </div>
                ))}
              </div>
            </div>

          </aside>
        </div>
      </main>
    </div>
  )
}

function Welcome({ onPrompt }: { onPrompt: (prompt: string) => Promise<void> }) {
  return (
    <div className="welcome">
      <h1>¿En qué necesitas ayuda?</h1>

      <div className="prompt-grid">
        {prompts.map(({ title, text, tone, icon: Icon }) => (
          <button
            key={title}
            className={`prompt-card prompt-${tone}`}
            onClick={() => void onPrompt(text)}
          >
            <span className="prompt-icon">
              <Icon size={20} />
            </span>
            <strong>{title}</strong>
            <p>{text}</p>
            <span className="prompt-action">
            Abrir consulta
              <ArrowUp size={14} />
            </span>
          </button>
        ))}
      </div>
    </div>
  )
}

interface MessageProps {
  message: ChatMessage
  copied: boolean
  onCopy: () => void
  onRetry: () => void
  onApproval: (approved: boolean) => void
  approvalBusy: boolean
}

function Message({
  message,
  copied,
  onCopy,
  onRetry,
  onApproval,
  approvalBusy,
}: MessageProps) {
  const isUser = message.role === 'user'
  return (
    <article className={`message-row ${isUser ? 'from-user' : 'from-agent'}`}>
      <div className={`message-avatar ${isUser ? 'user-avatar' : ''}`}>
        {isUser ? 'Tú' : <LogoMark />}
      </div>
      <div className="message-body">
        <div className="message-meta">
          <strong>{isUser ? 'Tú' : 'Specialist Mesh'}</strong>
          <span>
            {new Intl.DateTimeFormat(undefined, {
              hour: '2-digit',
              minute: '2-digit',
            }).format(new Date(message.createdAt))}
          </span>
        </div>
        <div className={`message-content ${message.status}`}>
          {message.approvalRequest ? (
            <ApprovalCard
              request={message.approvalRequest}
              decision={message.approvalDecision}
              busy={approvalBusy}
              onDecision={onApproval}
            />
          ) : message.content ? (
            isUser ? (
              <p>{message.content}</p>
            ) : (
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                components={{
                  a: ({ children, ...props }) => (
                    <a {...props} target="_blank" rel="noreferrer">
                      {children}
                    </a>
                  ),
                }}
              >
                {message.content}
              </ReactMarkdown>
            )
          ) : (
            <div className="typing-dots" aria-label="El agente está respondiendo">
              <span />
              <span />
              <span />
            </div>
          )}
        </div>
        {!isUser && message.content && (
          <div className="message-actions">
            <button onClick={onCopy}>
              {copied ? <Check size={14} /> : <Copy size={14} />}
              {copied ? 'Copiado' : 'Copiar'}
            </button>
            {(message.status === 'error' || message.status === 'stopped') && (
              <button onClick={onRetry}>
                <RefreshCw size={14} />
                Reintentar
              </button>
            )}
          </div>
        )}
      </div>
    </article>
  )
}

interface ApprovalCardProps {
  request: ApprovalRequest
  decision?: boolean
  busy: boolean
  onDecision: (approved: boolean) => void
}

function ApprovalCard({
  request,
  decision,
  busy,
  onDecision,
}: ApprovalCardProps) {
  const operationName = request.name.split('___').at(-1) ?? request.name
  const argumentText =
    typeof request.arguments === 'string'
      ? request.arguments
      : JSON.stringify(request.arguments ?? {}, null, 2)

  return (
    <section className="approval-card" aria-live="polite">
      <div className="approval-heading">
        <span className="approval-icon">
          <ShieldCheck size={17} />
        </span>
        <div>
          <strong>Aprobación requerida</strong>
          <span>La operación no se ejecutará hasta que la confirmes.</span>
        </div>
      </div>

      <dl className="approval-details">
        <div>
          <dt>Operación</dt>
          <dd>{operationName}</dd>
        </div>
        {argumentText && argumentText !== '{}' && (
          <div>
            <dt>Parámetros</dt>
            <dd>
              <pre>{argumentText}</pre>
            </dd>
          </div>
        )}
      </dl>

      {decision === undefined ? (
        <div className="approval-actions">
          <button
            className="approval-reject"
            disabled={busy}
            onClick={() => onDecision(false)}
          >
            Rechazar
          </button>
          <button disabled={busy} onClick={() => onDecision(true)}>
            <Check size={15} />
            Aprobar operación
          </button>
        </div>
      ) : (
        <div className={`approval-decision ${decision ? 'approved' : 'rejected'}`}>
          {decision ? <Check size={15} /> : <X size={15} />}
          {decision ? 'Aprobación concedida' : 'Aprobación denegada'}
        </div>
      )}
    </section>
  )
}

export default App
