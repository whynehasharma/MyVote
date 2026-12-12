# MyVote – Modern Online Voting System with Agentic AI VoteBot

A modern Online Voting System built with **React 18 + Vite**, **React Router v6**, **Web Crypto API (PBKDF2-SHA256)**, and an upgraded **Agentic AI VoteBot** powered by **Python FastAPI**, **LangChain**, **LangGraph**, **OpenAI API**, and role-aware **RAG**.

---

## 🤖 VoteBot – Agentic AI Voting Assistant

**VoteBot** combines a stateful **LangGraph** workflow, read-only **LangChain** tools, and verified **RAG** documentation while preserving MyVote's existing `localStorage` voting engine and Role-Based Access Control (RBAC):

* **LangGraph Stateful Workflow (`ai_service/app/agent/graph.py`)**:
  1. `guard_and_intent`: Classifies intent and enforces pre-LLM policy guards (blocking unauthorized vote casting/modification/deletion commands and voter-to-admin data requests).
  2. `agent_reasoner`: Invokes `ChatOpenAI` bound strictly to tools allowed for the server-verified user role (`voter` vs `admin`), preserving multi-turn thread history via `MemorySaver`.
  3. `secure_tools`: Re-validates RBAC per tool invocation, injects server-verified `user_id` and `user_role` via `RunnableConfig` (never trusted from client payloads or LLM arguments), executes read-only tools, and emits tool-execution badges.
  4. `response_finalizer`: Attaches role-allowlisted navigation cards and contextual follow-up suggestions.
* **Read-Only LangChain Tools (`ai_service/app/tools/voting_tools.py`)**:
  * `get_election_details`: Active/closed elections, closing deadlines, live countdowns, candidate counts, and candidate lists.
  * `get_candidate_information`: Factual candidate details and neutral, unbiased candidate comparisons using stored fields only.
  * `get_election_results`: Live/final vote tallies, share percentages, total ballots cast, and leader/tie status.
  * `get_voting_status`: Authenticated user's per-election eligibility, ballot completion status, and disabled-button reasons.
  * `get_voter_information`: Authenticated user's own non-sensitive profile summary and pending open elections.
  * `get_election_statistics` (**Admin-only**): Aggregated election counts, ballot totals, registered user role counts, and audit event summaries.
  * `retrieve_voting_documentation` (**Role-aware RAG**): Retrieves verified MyVote voting rules, one-vote guarantees, security notices, and role-scoped guides (`InMemoryVectorStore` + `OpenAIEmbeddings` with lexical fallback).
* **Security & Integrity**:
  * Backend validates HMAC-SHA256 Bearer session tokens and verifies passwords via PBKDF2-SHA256 matching `src/utils/crypto.js`.
  * Passwords, password hashes, session tokens, OpenAI API keys, and private voter identities are never sent to the LLM or frontend bundle.
  * Sliding-window rate limiting (`429 Too Many Requests`) and Pydantic input validation protect all endpoints.
  * VoteBot UI displays live AI status, loading feedback, tool-execution pills, clear error alerts with Retry, and persistent per-user chat history (`ov:chat_history:<userId>`).

---

## 🛠️ Technology Stack

| Layer | Technology |
|---|---|
| **Frontend** | React 18, Vite 6, React Router DOM v6, Lucide React, HTML5 Canvas 2D |
| **Frontend Persistence & Auth** | Browser `localStorage` + Web Crypto API (`PBKDF2-SHA256`, 100k iterations) |
| **AI Backend** | Python 3.12, FastAPI, Uvicorn, Pydantic v2 |
| **Agentic AI** | LangChain, LangGraph (`StateGraph` + `MemorySaver`), `langchain-openai`, RAG (`InMemoryVectorStore`) |

---

## 📁 Project Architecture

```
OnlineVotingSystem/
├── index.html
├── package.json
├── vite.config.js                   # Includes /api proxy -> http://127.0.0.1:8000
├── README.md
├── tests/
│   └── frontend-regression.test.mjs # Frontend service & VoteBot bridge tests
├── ai_service/                      # Python FastAPI + LangChain + LangGraph backend
│   ├── .env.example                 # Environment variable template
│   ├── pytest.ini
│   ├── requirements.txt
│   ├── app/
│   │   ├── main.py                  # FastAPI REST endpoints & CORS/rate limiting
│   │   ├── config.py                # Env-driven Pydantic settings
│   │   ├── models/schemas.py        # Request/response validation models
│   │   ├── security/
│   │   │   ├── auth.py              # PBKDF2-SHA256, HMAC Bearer tokens, RBAC guards
│   │   │   └── rate_limit.py        # Sliding-window rate limiter
│   │   ├── services/
│   │   │   └── state_store.py       # Thread-safe in-memory state mirror & queries
│   │   ├── rag/
│   │   │   ├── knowledge_docs.py    # Verified MyVote rules & procedural docs
│   │   │   └── retriever.py         # Role-filtered OpenAI vector + lexical RAG
│   │   ├── tools/
│   │   │   └── voting_tools.py      # 6 read-only schema tools + RAG tool
│   │   └── agent/
│   │       ├── state.py             # LangGraph AgentState TypedDict
│   │       ├── prompts.py           # Role-specific grounding & safety prompts
│   │       └── graph.py             # LangGraph StateGraph workflow & MemorySaver
│   └── tests/
│       ├── test_api_security.py     # Auth, PBKDF2, RBAC, sync & rate limit tests
│       └── test_agent_scenarios.py  # All 9 required agentic & security scenarios
└── src/
    ├── services/
    │   ├── apiClient.js             # REST client & sessionStorage Bearer manager
    │   ├── authService.js           # Local PBKDF2 auth + backend session sync
    │   ├── storageService.js        # LocalStorage wrapper + voted IDs helper
    │   └── chatbot/
    │       ├── chatbotService.js    # Calls /api/chat + enforces route allowlist
    │       └── ...                  # Chat history & navigation services
    ├── context/AppContext.jsx       # Global state + sanitized backend state sync
    ├── hooks/useChatbot.js          # Async AI chat, retry, health & session state
    └── components/chatbot/          # VoteBot UI with status, tools & error states
```

---

## ⚙️ Environment Variables (`ai_service/.env`)

Copy `ai_service/.env.example` to `ai_service/.env` and configure your OpenAI API key:

```env
OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4o-mini
OPENAI_EMBEDDING_MODEL=text-embedding-3-small
OPENAI_BASE_URL=
LLM_TEMPERATURE=0.2
LLM_TIMEOUT_SECONDS=30
LLM_MAX_TOKENS=700
AI_SESSION_SECRET=
SESSION_TTL_MINUTES=480
RATE_LIMIT_REQUESTS=30
RATE_LIMIT_WINDOW_SECONDS=60
AI_SERVICE_HOST=127.0.0.1
AI_SERVICE_PORT=8000
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
```

> **Note:** Never place `OPENAI_API_KEY` inside frontend files or `VITE_*` variables. It is read exclusively by the Python backend.

---

## ⚡ Installation & Execution

### 1. Frontend Setup
```bash
npm install
npm run dev
```
The frontend launches at `http://localhost:3000` and proxies `/api/*` requests to `http://127.0.0.1:8000`.

### 2. Python AI Service Setup
```bash
cd ai_service
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env   # Then add your OPENAI_API_KEY
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

### 3. Running Tests & Production Build
```bash
# Python backend & LangGraph agent tests
.\ai_service\.venv\Scripts\python.exe -m pytest -c ai_service\pytest.ini -v

# Frontend service & VoteBot bridge regression tests
node --test tests/frontend-regression.test.mjs

# Frontend production build
npm run build
```

---

## 🔒 Academic Demonstration Disclaimer
MyVote preserves client-side `localStorage` persistence with Web Crypto PBKDF2-SHA256 hashing alongside the Python FastAPI AI service for academic demonstration and prototyping. It is not intended for legally binding government elections.
