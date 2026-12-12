import React from 'react';
import { ArrowRight, AlertTriangle, CheckCircle2, RotateCcw, ShieldAlert } from 'lucide-react';

export default function ChatMessage({ message, onNavigate, onRetryMessage }) {
  const isUser = message.sender === 'user';
  const isError = Boolean(message.isError);

  // Safe React inline markdown formatter for **bold** and `inline code`
  const renderInline = (text) => {
    const parts = String(text).split(/(\*\*.*?\*\*|`[^`]+`)/g);
    return parts.map((part, pIdx) => {
      if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
        return <strong key={pIdx}>{part.slice(2, -2)}</strong>;
      }
      if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
        return (
          <code key={pIdx} className="votebot-inline-code">
            {part.slice(1, -1)}
          </code>
        );
      }
      return part;
    });
  };

  // Helper to format markdown-like text with bold, code, bullet lists, and numbered lists
  const renderFormattedContent = (content) => {
    if (!content) return null;
    const lines = content.split('\n');

    return lines.map((line, idx) => {
      const trimmed = line.trim();
      if (!trimmed) {
        return <div key={idx} style={{ height: '6px' }} />;
      }

      if (/^[-*•]\s+/.test(trimmed)) {
        const body = trimmed.replace(/^[-*•]\s+/, '');
        return (
          <div key={idx} className="votebot-list-line">
            <span className="votebot-list-bullet">•</span>
            <span>{renderInline(body)}</span>
          </div>
        );
      }

      const numMatch = trimmed.match(/^(\d+\.)\s+(.*)$/);
      if (numMatch) {
        return (
          <div key={idx} className="votebot-list-line">
            <span className="votebot-list-num">{numMatch[1]}</span>
            <span>{renderInline(numMatch[2])}</span>
          </div>
        );
      }

      return (
        <div key={idx} style={{ margin: '2px 0' }}>
          {renderInline(line)}
        </div>
      );
    });
  };

  const formatTime = (ts) => {
    if (!ts) return '';
    const date = new Date(ts);
    return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  };

  const toolsUsed = Array.isArray(message.toolsUsed) ? message.toolsUsed : [];

  return (
    <div className={`votebot-msg-row ${isUser ? 'user' : 'bot'}`}>
      <div className={`votebot-msg-bubble ${isError ? 'is-error' : ''}`}>
        {isError && (
          <div className="votebot-error-header">
            <AlertTriangle size={14} />
            <span>Assistant Unavailable</span>
          </div>
        )}

        {renderFormattedContent(message.content)}

        {/* Tool Execution Feedback Pills */}
        {!isUser && toolsUsed.length > 0 && (
          <div className="votebot-tools-row" aria-label="Tools used by VoteBot">
            {toolsUsed.map((t, idx) => (
              <span
                key={`${t.tool}-${idx}`}
                className={`votebot-tool-chip ${t.status === 'blocked' ? 'is-blocked' : ''}`}
                title={`Tool: ${t.tool} (${t.status})`}
              >
                {t.status === 'blocked' ? <ShieldAlert size={11} /> : <CheckCircle2 size={11} />}
                <span>{t.label || t.tool}</span>
              </span>
            ))}
          </div>
        )}

        {/* Retry Button on Transient Errors */}
        {isError && message.retryQuery && onRetryMessage && (
          <button
            type="button"
            className="votebot-retry-btn"
            onClick={() => onRetryMessage(message.retryQuery)}
          >
            <RotateCcw size={13} />
            <span>Retry request</span>
          </button>
        )}

        {/* Clickable Navigation Card */}
        {message.navigation && onNavigate && (
          <div
            className="votebot-nav-card"
            onClick={() => onNavigate(message.navigation.path)}
            title={`Navigate to ${message.navigation.label}`}
          >
            <span>{message.navigation.label}</span>
            <ArrowRight size={15} />
          </div>
        )}

        <div className="votebot-msg-time">{formatTime(message.timestamp)}</div>
      </div>
    </div>
  );
}
