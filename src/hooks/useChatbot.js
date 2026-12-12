import { useState, useEffect, useCallback, useRef } from 'react';
import { useAuth } from './useAuth';
import { chatbotService } from '../services/chatbot/chatbotService';
import { chatHistoryService } from '../services/chatbot/chatHistoryService';
import { ApiError } from '../services/apiClient';
import { uid } from '../utils/helpers';

const SESSION_PREFIX = 'ov:chat_session:';

function getOrCreateSessionId(userId) {
  if (!userId) return 'default';
  const key = `${SESSION_PREFIX}${userId}`;
  try {
    let existing = sessionStorage.getItem(key);
    if (!existing) {
      existing = uid('sess').replace(/[^A-Za-z0-9_-]/g, '');
      sessionStorage.setItem(key, existing);
    }
    return existing;
  } catch {
    return 'default';
  }
}

function rotateSessionId(userId) {
  if (!userId) return 'default';
  const next = uid('sess').replace(/[^A-Za-z0-9_-]/g, '');
  try {
    sessionStorage.setItem(`${SESSION_PREFIX}${userId}`, next);
  } catch {
    // Ignore
  }
  return next;
}

export function useChatbot() {
  const { currentUser } = useAuth();
  const [isOpen, setIsOpen] = useState(false);
  const [isMinimized, setIsMinimized] = useState(false);
  const [isTyping, setIsTyping] = useState(false);
  const [hasUnread, setHasUnread] = useState(false);
  const [aiStatus, setAiStatus] = useState('checking'); // 'online' | 'offline' | 'checking'
  const [messages, setMessages] = useState([]);
  const [sessionId, setSessionId] = useState('default');

  const activeUserIdRef = useRef(currentUser?.id);
  const isOpenRef = useRef(isOpen);
  const isMinimizedRef = useRef(isMinimized);

  useEffect(() => {
    isOpenRef.current = isOpen;
    isMinimizedRef.current = isMinimized;
  }, [isOpen, isMinimized]);

  const refreshHealth = useCallback(async () => {
    setAiStatus('checking');
    const status = await chatbotService.checkAvailability();
    setAiStatus(status.reachable && status.llmConfigured ? 'online' : 'offline');
    return status;
  }, []);

  // Initialize or swap history whenever currentUser changes
  useEffect(() => {
    activeUserIdRef.current = currentUser?.id;
    if (!currentUser) {
      setMessages([]);
      setIsOpen(false);
      setIsMinimized(false);
      setAiStatus('checking');
      return;
    }

    setSessionId(getOrCreateSessionId(currentUser.id));

    const saved = chatHistoryService.getHistory(currentUser.id);
    if (saved && saved.length > 0) {
      setMessages(saved);
    } else {
      const initial = [chatbotService.getInitialWelcomeMessage(currentUser)];
      setMessages(initial);
      chatHistoryService.saveHistory(currentUser.id, initial);
    }
    setHasUnread(false);
  }, [currentUser]);

  // Check AI backend health when the chat window opens
  useEffect(() => {
    if (isOpen && currentUser) {
      refreshHealth();
    }
  }, [isOpen, currentUser, refreshHealth]);

  const toggleOpen = useCallback(() => {
    setIsOpen((prev) => {
      const next = !prev;
      if (next) {
        setHasUnread(false);
        setIsMinimized(false);
      }
      return next;
    });
  }, []);

  const toggleMinimize = useCallback(() => {
    setIsMinimized((prev) => !prev);
  }, []);

  const executeBotQuery = useCallback(
    async (cleanText, { appendUserMessage = true } = {}) => {
      if (!cleanText || isTyping || !currentUser) return;

      if (appendUserMessage) {
        const userMsg = {
          id: uid('msg'),
          sender: 'user',
          content: cleanText,
          timestamp: Date.now(),
          type: 'text'
        };

        setMessages((prev) => {
          const updated = [...prev, userMsg];
          chatHistoryService.saveHistory(currentUser.id, updated);
          return updated;
        });
      }

      setIsTyping(true);

      try {
        const botMsg = await chatbotService.processUserMessage(cleanText, currentUser, {
          sessionId
        });

        if (activeUserIdRef.current === currentUser.id) {
          setAiStatus('online');
          setMessages((prev) => {
            const withoutOldErrors = prev.filter((m) => !m.isError);
            const updated = [...withoutOldErrors, botMsg];
            chatHistoryService.saveHistory(currentUser.id, updated);
            return updated;
          });

          if (!isOpenRef.current || isMinimizedRef.current) {
            setHasUnread(true);
          }
        }
      } catch (err) {
        console.error('[useChatbot] AI request error:', err);
        if (activeUserIdRef.current !== currentUser.id) return;

        const isUnavailable =
          err instanceof ApiError &&
          (err.code === 'AI_SERVICE_UNAVAILABLE' || err.code === 'TIMEOUT');
        if (isUnavailable) {
          setAiStatus('offline');
        }

        const errorText =
          err instanceof ApiError
            ? err.message
            : 'Unable to process your request right now. Please try again.';

        const errorMsg = {
          id: uid('err'),
          sender: 'bot',
          content: errorText,
          timestamp: Date.now(),
          type: 'error',
          isError: true,
          errorCode: err instanceof ApiError ? err.code : 'UNKNOWN',
          retryQuery: cleanText,
          quickReplies:
            currentUser.role === 'admin'
              ? ['Show election statistics', 'Show active elections']
              : ['Show active elections', 'How do I vote?']
        };

        setMessages((prev) => [...prev, errorMsg]);
      } finally {
        setIsTyping(false);
      }
    },
    [isTyping, currentUser, sessionId]
  );

  const sendMessage = useCallback(
    async (text) => {
      if (!text || !text.trim()) return;
      await executeBotQuery(text.trim(), { appendUserMessage: true });
    },
    [executeBotQuery]
  );

  const retryMessage = useCallback(
    async (queryText) => {
      if (!queryText || isTyping) return;
      setMessages((prev) => prev.filter((m) => !m.isError));
      await executeBotQuery(queryText, { appendUserMessage: false });
    },
    [executeBotQuery, isTyping]
  );

  const clearChat = useCallback(() => {
    if (!currentUser) return;
    chatbotService.clearSession(currentUser, sessionId);
    const nextSessionId = rotateSessionId(currentUser.id);
    setSessionId(nextSessionId);

    chatHistoryService.clearHistory(currentUser.id);
    const initial = [chatbotService.getInitialWelcomeMessage(currentUser)];
    setMessages(initial);
    chatHistoryService.saveHistory(currentUser.id, initial);
    setHasUnread(false);
  }, [currentUser, sessionId]);

  return {
    isOpen,
    isMinimized,
    isTyping,
    hasUnread,
    aiStatus,
    messages,
    toggleOpen,
    toggleMinimize,
    sendMessage,
    retryMessage,
    clearChat
  };
}
