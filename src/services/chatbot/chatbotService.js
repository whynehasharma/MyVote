/**
 * VoteBot Agentic AI Coordinator Service
 * Connects VoteBot to the Python FastAPI + LangChain + LangGraph backend
 * while enforcing role-validated navigation and sanitized state sync.
 */

import { ApiError, apiClient } from '../apiClient';
import { electionService } from '../electionService';
import { storageService } from '../storageService';
import { navigationService } from './navigationService';
import { uid } from '../../utils/helpers';

async function syncCurrentStateForChat(currentUser) {
  if (!currentUser?.id || !apiClient.getToken(currentUser.id)) return;
  try {
    const freshElections = electionService.checkAutoClosures();
    const votedElectionIds = storageService.getVotedElectionIds(currentUser.id);

    if (currentUser.role === 'admin') {
      await apiClient.syncAdminState(currentUser.id, {
        elections: freshElections,
        users: storageService.getUsers(),
        auditLogs: storageService.getAuditLogs(),
        votedElectionIds
      });
    } else {
      await apiClient.syncVoterVotes(currentUser.id, votedElectionIds);
    }
  } catch {
    // Allow /api/chat to surface connection or auth errors consistently
  }
}

export const chatbotService = {
  /**
   * Check whether the Python AI service is reachable and LLM-configured.
   */
  async checkAvailability() {
    try {
      const health = await apiClient.checkHealth();
      return {
        reachable: true,
        llmConfigured: Boolean(health?.llm_configured),
        model: health?.model || null
      };
    } catch {
      return {
        reachable: false,
        llmConfigured: false,
        model: null
      };
    }
  },

  /**
   * Process a natural-language user query via the LangGraph AI agent API.
   */
  async processUserMessage(queryText, currentUser, { sessionId = 'default' } = {}) {
    if (!currentUser?.id) {
      throw new ApiError('You must be signed in to use VoteBot.', {
        status: 401,
        code: 'UNAUTHORIZED'
      });
    }

    if (!apiClient.getToken(currentUser.id)) {
      const health = await this.checkAvailability();
      if (!health.reachable) {
        throw new ApiError(
          'VoteBot AI service is currently unavailable. Please make sure the Python AI backend is running and try again.',
          { status: 503, code: 'AI_SERVICE_UNAVAILABLE' }
        );
      }
      throw new ApiError(
        'Your backend AI session is not active yet. Please log out and sign back in to authenticate VoteBot.',
        { status: 401, code: 'UNAUTHORIZED' }
      );
    }

    await syncCurrentStateForChat(currentUser);

    let response;
    try {
      response = await apiClient.sendChatMessage(currentUser.id, {
        message: queryText,
        sessionId
      });
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        apiClient.clearToken(currentUser.id);
      }
      throw err;
    }

    let safeNavigation = null;
    if (
      response?.navigation?.path &&
      navigationService.canAccess(response.navigation.path, currentUser.role)
    ) {
      safeNavigation = {
        path: response.navigation.path,
        label: response.navigation.label || 'Open Page'
      };
    }

    return {
      id: uid('msg'),
      sender: 'bot',
      content: response.answer,
      timestamp: response.timestamp || Date.now(),
      type: safeNavigation ? 'navigation' : 'structured',
      navigation: safeNavigation,
      quickReplies: Array.isArray(response.suggested_followups)
        ? response.suggested_followups
        : [],
      toolsUsed: Array.isArray(response.tools_used) ? response.tools_used : [],
      intent: response.intent || 'general',
      policyBlocked: Boolean(response.policy_blocked),
      isError: false
    };
  },

  async clearSession(currentUser, sessionId = 'default') {
    if (!currentUser?.id) return;
    try {
      await apiClient.clearChatSession(currentUser.id, sessionId);
    } catch {
      // Ignore backend cleanup errors if offline
    }
  },

  /**
   * Generate role-tailored initial greeting
   */
  getInitialWelcomeMessage(currentUser) {
    const isAdmin = currentUser?.role === 'admin';
    const userName = currentUser?.name ? currentUser.name.split(' ')[0] : 'there';

    if (isAdmin) {
      return {
        id: 'welcome_msg',
        sender: 'bot',
        content: `Hello, **${userName}**! I'm **VoteBot**, your AI-powered administrative assistant. Ask me in natural language about election statistics, live results, candidates, deadlines, or administrative workflows.`,
        timestamp: Date.now(),
        type: 'text',
        quickReplies: [
          'Show election statistics',
          'Show active elections',
          'Who is leading the election results?',
          'How do I create an election?'
        ]
      };
    }

    return {
      id: 'welcome_msg',
      sender: 'bot',
      content: `Hello, **${userName}**! Welcome to MyVote. I'm **VoteBot**, your AI voting assistant. Ask me about active elections, candidate comparisons, voting deadlines, your voting status, or how voting works.`,
      timestamp: Date.now(),
      type: 'text',
      quickReplies: [
        'Show active elections',
        'Compare candidates',
        'Check my voting status',
        'How do I vote?'
      ]
    };
  }
};
