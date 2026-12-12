import test from 'node:test';
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { register } from 'node:module';

// Resolve Vite-style extensionless relative imports in Node ESM tests without altering src/
register(
  'data:text/javascript,' +
    encodeURIComponent(`
      export async function resolve(specifier, context, nextResolve) {
        try {
          return await nextResolve(specifier, context);
        } catch (err) {
          if ((specifier.startsWith('./') || specifier.startsWith('../')) && !specifier.endsWith('.js')) {
            return nextResolve(specifier + '.js', context);
          }
          throw err;
        }
      }
    `)
);

// Minimal browser globals shim for testing existing React service modules in Node 22
function createStorageShim() {
  const store = new Map();
  return {
    get length() {
      return store.size;
    },
    key(idx) {
      return Array.from(store.keys())[idx] ?? null;
    },
    getItem(k) {
      return store.has(k) ? store.get(k) : null;
    },
    setItem(k, v) {
      store.set(k, String(v));
    },
    removeItem(k) {
      store.delete(k);
    },
    clear() {
      store.clear();
    }
  };
}

globalThis.localStorage = createStorageShim();
globalThis.sessionStorage = createStorageShim();
globalThis.window = { crypto: webcrypto };

const { storageService } = await import('../src/services/storageService.js');
const { authService } = await import('../src/services/authService.js');
const { electionService } = await import('../src/services/electionService.js');
const { votingService } = await import('../src/services/votingService.js');
const { apiClient, ApiError } = await import('../src/services/apiClient.js');
const { chatbotService } = await import('../src/services/chatbot/chatbotService.js');

test('existing PBKDF2 authentication, election management, and one-vote enforcement work cleanly', async () => {
  storageService.clearAllData();
  globalThis.sessionStorage.clear();

  // Mock fetch offline to verify localStorage login/voting never depends on AI service
  globalThis.fetch = async () => {
    throw new TypeError('connect ECONNREFUSED');
  };

  const admin = await authService.login('admin@example.com', 'admin');
  assert.equal(admin.role, 'admin');

  const created = electionService.createElection({ title: 'Regression Election 2026' }, admin);
  electionService.addCandidate(created.id, 'Candidate Alpha', admin);
  const activeEl = electionService.toggleElection(created.id, admin);
  assert.equal(activeEl.active, true);

  authService.logout();

  const voter = await authService.login('voter@example.com', 'voter');
  assert.equal(voter.role, 'voter');
  assert.equal(votingService.hasUserVoted(created.id, voter.id), false);

  const candId = activeEl.candidates[0].id;
  const updated = votingService.castVote(created.id, candId, voter);
  assert.equal(updated.votes[candId], 1);
  assert.equal(votingService.hasUserVoted(created.id, voter.id), true);

  assert.throws(
    () => votingService.castVote(created.id, candId, voter),
    /already voted/i
  );
});

test('chatbotService surfaces clear error when AI service is unavailable', async () => {
  storageService.clearAllData();
  globalThis.sessionStorage.clear();

  globalThis.fetch = async () => {
    throw new TypeError('connect ECONNREFUSED');
  };

  const voter = await authService.login('voter@example.com', 'voter');
  await assert.rejects(
    () => chatbotService.processUserMessage('Show active elections', voter),
    (err) => err instanceof ApiError && err.code === 'AI_SERVICE_UNAVAILABLE'
  );
});

test('chatbotService forwards authenticated chat and enforces frontend route allowlist on navigation', async () => {
  storageService.clearAllData();
  globalThis.sessionStorage.clear();

  globalThis.fetch = async (url, init) => {
    if (url === '/api/auth/login') {
      return new Response(
        JSON.stringify({
          access_token: 'mock_hmac_token',
          token_type: 'bearer',
          user: { id: 'voter', name: 'Sample Voter', email: 'voter@example.com', role: 'voter' }
        }),
        { status: 200, headers: { 'content-type': 'application/json' } }
      );
    }
    if (url === '/api/state/voter-sync') {
      return new Response(JSON.stringify({ status: 'synced', voted_election_ids: [] }), {
        status: 200,
        headers: { 'content-type': 'application/json' }
      });
    }
    if (url === '/api/chat') {
      const parsedBody = JSON.parse(init.body);
      assert.equal(init.headers.Authorization, 'Bearer mock_hmac_token');
      assert.equal(parsedBody.role, undefined); // Frontend never sends spoofable role claim
      return new Response(
        JSON.stringify({
          answer: 'Here are the active elections.',
          session_id: parsedBody.session_id,
          intent: 'election_info',
          role: 'voter',
          tools_used: [{ tool: 'get_election_details', label: 'Election Details', status: 'success' }],
          // Even if backend returned an admin route unexpectedly, frontend allowlist blocks it for voter
          navigation: { path: '/users', label: 'Users' },
          suggested_followups: ['Compare candidates'],
          policy_blocked: false,
          timestamp: Date.now()
        }),
        { status: 200, headers: { 'content-type': 'application/json' } }
      );
    }
    return new Response(JSON.stringify({ status: 'ok' }), {
      status: 200,
      headers: { 'content-type': 'application/json' }
    });
  };

  const voter = await authService.login('voter@example.com', 'voter');
  const botMsg = await chatbotService.processUserMessage('Show active elections', voter, {
    sessionId: 'sess_test'
  });

  assert.equal(botMsg.content, 'Here are the active elections.');
  assert.equal(botMsg.toolsUsed.length, 1);
  assert.equal(botMsg.navigation, null); // /users rejected by voter allowlist
  assert.deepEqual(botMsg.quickReplies, ['Compare candidates']);
});
