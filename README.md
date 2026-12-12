# MyVote – Modern Online Voting System with Agentic AI VoteBot

A modern full-stack Online Voting System built with **React 18, Vite, FastAPI, and SQLite**, featuring secure voter authentication, election management, results analytics, and an Agentic AI-powered voting assistant.

VoteBot integrates **Google Gemini API, LangChain, LangGraph, and Retrieval-Augmented Generation (RAG)** to provide role-aware election assistance through intelligent tool calling and controlled access to voting information.

---

## 🤖 VoteBot – Agentic AI Voting Assistant

VoteBot combines a stateful **LangGraph workflow**, read-only **LangChain tools**, and role-aware RAG to provide reliable election assistance while respecting MyVote's Role-Based Access Control (RBAC).

### 1. LangGraph Stateful Workflow

Implemented in `ai_service/app/agent/graph.py`.

The agent follows a structured workflow:

1. **Guard and Intent:** Identifies user intent and applies policy checks before processing requests, blocking unauthorized voting operations and voter access to administrative information.
2. **Agent Reasoner:** Uses `ChatGoogleGenerativeAI` with the Google Gemini API to understand queries and select appropriate tools based on the authenticated user's role.
3. **Secure Tools:** Revalidates permissions before tool execution and injects server-verified user identity and role information.
4. **Response Finalizer:** Generates responses with relevant navigation options and contextual follow-up suggestions.

The workflow uses LangGraph state management and `MemorySaver` to maintain conversational context.

### 2. LangChain Tools

Implemented in `ai_service/app/tools/voting_tools.py`.

VoteBot uses read-only tools to retrieve information from the voting system:

- **get_election_details:** Retrieves election details, deadlines, candidate counts, and election status.
- **get_candidate_information:** Provides factual candidate information and neutral comparisons.
- **get_election_results:** Retrieves live or final vote counts, percentages, and election standings.
- **get_voting_status:** Checks the authenticated user's voting eligibility and ballot completion status.
- **get_voter_information:** Retrieves the authenticated user's permitted profile information and pending elections.
- **get_election_statistics (Admin-only):** Provides aggregated election statistics and audit information.
- **retrieve_voting_documentation:** Uses role-aware RAG to retrieve verified voting rules, security notices, and procedural documentation.

### 3. Retrieval-Augmented Generation (RAG)

VoteBot uses RAG to retrieve relevant information from verified MyVote documentation before generating responses.

- Google Gemini embeddings for document representation.
- In-memory vector storage using `InMemoryVectorStore`.
- Lexical retrieval fallback.
- Role-filtered documentation retrieval.
- Grounded responses based on available voting documentation.

### 4. Security and Access Control

- Role-Based Access Control (RBAC) for voter and administrator permissions.
- Server-side verification of HMAC-SHA256 Bearer session tokens.
- PBKDF2-SHA256 password verification compatible with the frontend authentication implementation.
- Server-verified user identity and role injection into tool execution.
- Read-only AI tools to prevent VoteBot from directly modifying voting records.
- Input validation using Pydantic.
- Sliding-window API rate limiting.
- Sensitive credentials and authentication data are excluded from LLM prompts.

### 5. VoteBot User Interface

- AI availability and connection status.
- Loading indicators and tool-execution badges.
- Error alerts with retry functionality.
- Persistent per-user chat history.
- Role-aware navigation and follow-up suggestions.

---

## 🛠️ Technology Stack

| Layer | Technologies |
|---|---|
| Frontend | React 18, Vite 6, React Router DOM v6, Lucide React |
| Frontend Authentication | Web Crypto API, PBKDF2-SHA256 |
| Frontend Persistence | Browser localStorage |
| Backend | Python 3.12, FastAPI, Uvicorn, Pydantic v2 |
| Generative AI | Google Gemini API |
| Agentic AI | LangChain, LangGraph, StateGraph, MemorySaver |
| RAG | Google Gemini Embeddings, InMemoryVectorStore, Lexical Retrieval |
| Database | SQLite |
| Security | HMAC-SHA256, PBKDF2-SHA256, RBAC |
| Testing | Pytest, Node.js Test Runner |

---

## 📁 Project Architecture

```text
OnlineVotingSystem/
│
├── index.html
├── package.json
├── vite.config.js
├── README.md
│
├── tests/
│   └── frontend-regression.test.mjs
│
├── ai_service/
│   ├── .env.example
│   ├── requirements.txt
│   ├── pytest.ini
│   │
│   ├── app/
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── models/
│   │   │   └── schemas.py
│   │   ├── security/
│   │   │   ├── auth.py
│   │   │   └── rate_limit.py
│   │   ├── services/
│   │   │   └── state_store.py
│   │   ├── rag/
│   │   │   ├── knowledge_docs.py
│   │   │   └── retriever.py
│   │   ├── tools/
│   │   │   └── voting_tools.py
│   │   └── agent/
│   │       ├── state.py
│   │       ├── prompts.py
│   │       └── graph.py
│   │
│   └── tests/
│       ├── test_api_security.py
│       └── test_agent_scenarios.py
│
└── src/
    ├── services/
    │   ├── apiClient.js
    │   ├── authService.js
    │   ├── storageService.js
    │   └── chatbot/
    ├── context/
    │   └── AppContext.jsx
    ├── hooks/
    │   └── useChatbot.js
    └── components/
        └── chatbot/
```

---

## ⚙️ Environment Configuration

Create `ai_service/.env` using the provided `.env.example` file.

Configure your Google Gemini API credentials and application settings:

```env
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_EMBEDDING_MODEL=gemini-embedding-001

LLM_TEMPERATURE=0.2
LLM_TIMEOUT_SECONDS=30
LLM_MAX_TOKENS=700

AI_SESSION_SECRET=your_session_secret
SESSION_TTL_MINUTES=480

RATE_LIMIT_REQUESTS=30
RATE_LIMIT_WINDOW_SECONDS=60

AI_SERVICE_HOST=127.0.0.1
AI_SERVICE_PORT=8000

CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
```

**Important:** Use the exact variable names and values from your current `ai_service/.env.example`. Never commit `.env` files or expose API keys in frontend code.

---

## ⚡ Installation and Execution

### Prerequisites

- Node.js and npm
- Python 3.12
- Google Gemini API key

### 1. Clone the Repository

```bash
git clone https://github.com/whynehasharma/MyVote.git
cd MyVote
```

### 2. Set Up the Frontend

```bash
npm install
npm run dev
```

The frontend launches at:

```text
http://localhost:5173
```

### 3. Set Up the Python AI Backend

Open a separate terminal:

```bash
cd ai_service
python -m venv .venv
```

Activate the virtual environment on Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Configure the environment:

```powershell
Copy-Item .env.example .env
```

Add your Gemini API key and other required configuration to `.env`.

Start the backend:

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Backend API:

```text
http://127.0.0.1:8000
```

API documentation:

```text
http://127.0.0.1:8000/docs
```

---

## 🧪 Testing

### Backend Tests

From the project root:

```powershell
.\ai_service\.venv\Scripts\python.exe -m pytest -c ai_service\pytest.ini -v
```

### Frontend Regression Tests

```bash
node --test tests/frontend-regression.test.mjs
```

### Production Build

```bash
npm run build
```

---

## 🔒 Academic Demonstration Disclaimer

MyVote is an academic demonstration and prototype of an online voting platform with an integrated Agentic AI assistant.

The frontend voting engine uses browser-based localStorage persistence, while the Python FastAPI service supports VoteBot functionality and related data retrieval.

It is not intended for legally binding government elections or production-grade electoral deployment.

---

## 👩‍💻 Author

**Neha Sharma**

- GitHub: https://github.com/whynehasharma
- LinkedIn: https://linkedin.com/in/neha-sharma-8b398b2a2/
