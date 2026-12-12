import React from 'react';

export default function TypingIndicator() {
  return (
    <div className="votebot-msg-row bot">
      <div className="votebot-typing-bubble" aria-label="VoteBot is thinking">
        <span className="votebot-dot" />
        <span className="votebot-dot" />
        <span className="votebot-dot" />
        <span className="votebot-typing-label">Thinking...</span>
      </div>
    </div>
  );
}
