/**
 * REST API Client for communicating with the VoteBot Python FastAPI AI Service.
 *
 * Security notes:
 * - Never embeds or handles OpenAI API keys (stored strictly on backend).
 * - Stores short-lived HMAC-signed session tokens in sessionStorage per userId.
 * - Never sends plaintext passwords during state synchronization.
 */

const TOKEN_PREFIX = 'ov:ai_token:';
const CHAT_TIMEOUT_MS = 35000;
const SHORT_TIMEOUT_MS = 6000;

export class ApiError extends Error {
  constructor(message, { status = 0, code = 'API_ERROR' } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

function getTokenKey(userId) {
  return userId ? `${TOKEN_PREFIX}${userId}` : null;
}

export const apiClient = {
  getToken(userId) {
    const key = getTokenKey(userId);
    if (!key) return null;
    try {
      return sessionStorage.getItem(key);
    } catch {
      return null;
    }
  },

  setToken(userId, token) {
    const key = getTokenKey(userId);
    if (!key || !token) return;
    try {
      sessionStorage.setItem(key, token);
    } catch {
      // Ignore storage errors in restricted environments
    }
  },

  clearToken(userId) {
    const key = getTokenKey(userId);
    if (!key) return;
    try {
      sessionStorage.removeItem(key);
    } catch {
      // Ignore
    }
  },

  async request(path, { method = 'GET', body = null, userId = null, timeoutMs = SHORT_TIMEOUT_MS } = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);

    const headers = {
      'Content-Type': 'application/json'
    };
    const token = userId ? this.getToken(userId) : null;
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }

    try {
      const response = await fetch(path, {
        method,
        headers,
        body: body !== null ? JSON.stringify(body) : undefined,
        signal: controller.signal
      });

      let data = null;
      const contentType = response.headers.get('content-type') || '';
      if (contentType.includes('application/json')) {
        data = await response.json().catch(() => null);
      } else {
        const text = await response.text().catch(() => '');
        data = text ? { detail: text } : null;
      }

      if (!response.ok) {
        const detail = data?.detail || `Request failed with status ${response.status}.`;
        if (response.status === 401) {
          throw new ApiError(detail, { status: 401, code: 'UNAUTHORIZED' });
        }
        if (response.status === 403) {
          throw new ApiError(detail, { status: 403, code: 'FORBIDDEN' });
        }
        if (response.status === 429) {
          throw new ApiError(detail, { status: 429, code: 'RATE_LIMITED' });
        }
        if (response.status === 502 || response.status === 503 || response.status === 504) {
          throw new ApiError(detail, { status: response.status, code: 'AI_SERVICE_UNAVAILABLE' });
        }
        // Vite dev proxy returns 500 when backend port is unreachable
        if (response.status === 500 && !data?.detail) {
          throw new ApiError('VoteBot AI backend service is unreachable.', {
            status: 500,
            code: 'AI_SERVICE_UNAVAILABLE'
          });
        }
        throw new ApiError(detail, { status: response.status, code: 'API_ERROR' });
      }

      return data;
    } catch (err) {
      if (err instanceof ApiError) {
        throw err;
      }
      if (err?.name === 'AbortError') {
        throw new ApiError('VoteBot AI request timed out. Please try again.', {
          status: 504,
          code: 'TIMEOUT'
        });
      }
      throw new ApiError('Unable to reach the VoteBot AI service. Please ensure the backend is running.', {
        status: 0,
        code: 'AI_SERVICE_UNAVAILABLE'
      });
    } finally {
      clearTimeout(timer);
    }
  },

  async checkHealth() {
    return this.request('/api/health', { method: 'GET', timeoutMs: 3500 });
  },

  async loginSession(email, password) {
    const data = await this.request('/api/auth/login', {
      method: 'POST',
      body: { email, password }
    });
    if (data?.access_token && data?.user?.id) {
      this.setToken(data.user.id, data.access_token);
    }
    return data;
  },

  async signupSession({ id, name, email, password, role }) {
    const data = await this.request('/api/auth/signup', {
      method: 'POST',
      body: { id, name, email, password, role }
    });
    if (data?.access_token && data?.user?.id) {
      this.setToken(data.user.id, data.access_token);
    }
    return data;
  },

  async logoutSession(userId) {
    try {
      if (this.getToken(userId)) {
        await this.request('/api/auth/logout', { method: 'POST', userId });
      }
    } finally {
      this.clearToken(userId);
    }
  },

  async syncChangePassword(userId, { currentPassword, newPassword, targetUserId }) {
    if (!this.getToken(userId)) return null;
    return this.request('/api/auth/change-password', {
      method: 'POST',
      userId,
      body: {
        current_password: currentPassword || null,
        new_password: newPassword,
        target_user_id: targetUserId || null
      }
    });
  },

  async syncProfile(userId, { name, email }) {
    if (!this.getToken(userId)) return null;
    return this.request('/api/auth/profile', {
      method: 'PUT',
      userId,
      body: { name, email }
    });
  },

  async syncAdminState(userId, { elections = [], users = null, auditLogs = null, votedElectionIds = null }) {
    if (!this.getToken(userId)) return null;

    // Strip any plaintext secrets; forward only PBKDF2 hashes when present
    const sanitizedUsers = Array.isArray(users)
      ? users.map((u) => ({
          id: u.id,
          name: u.name,
          email: u.email,
          role: u.role === 'admin' ? 'admin' : 'voter',
          status: u.status || 'active',
          createdAt: u.createdAt || null,
          passwordHash:
            typeof u.password === 'string' && u.password.startsWith('pbkdf2$')
              ? u.password
              : null
        }))
      : null;

    const sanitizedElections = Array.isArray(elections)
      ? elections.map((el) => ({
          id: el.id,
          title: el.title,
          active: Boolean(el.active),
          ends: el.ends || null,
          candidates: (el.candidates || []).map((c) => ({ id: c.id, label: c.label })),
          votes: el.votes || {},
          createdAt: el.createdAt || null
        }))
      : [];

    const sanitizedAudit = Array.isArray(auditLogs)
      ? auditLogs.slice(0, 1000).map((entry) => ({
          id: entry.id,
          time: entry.time,
          action: entry.action,
          user: entry.user || 'system',
          meta: entry.meta || {}
        }))
      : null;

    return this.request('/api/state/sync', {
      method: 'POST',
      userId,
      body: {
        elections: sanitizedElections,
        users: sanitizedUsers,
        audit_logs: sanitizedAudit,
        voted_election_ids: votedElectionIds
      }
    });
  },

  async syncVoterVotes(userId, votedElectionIds) {
    if (!this.getToken(userId)) return null;
    return this.request('/api/state/voter-sync', {
      method: 'POST',
      userId,
      body: { voted_election_ids: votedElectionIds || [] }
    });
  },

  async syncCastVote(userId, { electionId, candidateId, votedElectionIds }) {
    if (!this.getToken(userId)) return null;
    return this.request('/api/state/vote-recorded', {
      method: 'POST',
      userId,
      body: {
        election_id: electionId,
        candidate_id: candidateId,
        voted_election_ids: votedElectionIds || []
      }
    });
  },

  async resetBackendState(userId) {
    if (!this.getToken(userId)) return null;
    return this.request('/api/admin/reset', {
      method: 'POST',
      userId
    });
  },

  async sendChatMessage(userId, { message, sessionId = 'default' }) {
    return this.request('/api/chat', {
      method: 'POST',
      userId,
      timeoutMs: CHAT_TIMEOUT_MS,
      body: {
        message,
        session_id: sessionId
      }
    });
  },

  async clearChatSession(userId, sessionId = 'default') {
    if (!this.getToken(userId)) return null;
    return this.request('/api/chat/clear', {
      method: 'POST',
      userId,
      body: { session_id: sessionId }
    });
  }
};
