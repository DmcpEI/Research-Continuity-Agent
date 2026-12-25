import { type ReactNode, useEffect, useMemo, useState } from 'react';
import {
  type ApiAgentResponse,
  type ApiAgentToolCall,
  type ApiAgentTrace,
  type ApiCitation,
  ApiError,
  type ApiSourceSummary,
  sendAgent,
} from '../../api/client';
import { CitedAnswer } from '../chat/CitedAnswer';
import { citeText, toSourceId } from '../chat/citations';
import { QuestionBox } from '../chat/QuestionBox';
import { agentExamples, displayTitle } from '../chat/suggestions';
import { SourcePanel } from '../viewer/SourcePanel';
import { useSources } from '../../hooks/useSources';
import { saveToStorage } from '../../storage';

const STOP_REASONS: Record<string, string> = {
  final_answer: 'Finished with an answer.',
  empty_final_answer: 'The model ended without writing an answer.',
  unparsed_tool_call: 'The model asked for a tool in a form RCA could not read.',
  clarification_needed: 'Stopped to ask for a clearer title or author.',
  max_iterations: 'Stopped after the maximum of 10 steps, before a final answer.',
  error: 'Stopped on an error.',
  fallback_no_tools: 'The model could not call tools, so RCA searched once and answered from that.',
};

/** One sentence for a trace's stop reason; an unknown (newer server) reason is shown as is. */
export function stopReasonText(reason: string | null | undefined): string {
  if (!reason) {
    return '--';
  }
  return STOP_REASONS[reason] ?? `Stopped: ${reason}`;
}

const AGENT_MODEL_STORAGE_KEY = 'rca-current-agent-model';

type AgentMessage = {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  trace?: ApiAgentTrace | null;
  error?: string | null;
};

/** The sources an answer names, with the titles the library has for them. */
function citedSources(answer: string, sources: ApiSourceSummary[] | undefined): ApiCitation[] {
  const ids = (answer.match(/(?:src|chk):[^\s\]]+/g) ?? []).map((id) => toSourceId(id.replace(/[),.;:!?]+$/, '')));
  // A source the library does not have is left out once the library is known: the model made it up.
  const known = [...new Set(ids)].filter((id) => !sources || sources.some((source) => source.id === id));
  return known.map((id) => ({
    source_id: id,
    title: sources?.find((source) => source.id === id)?.title ?? id,
    excerpt: '',
  }));
}

function TaskAnswer({
  content,
  sources,
  onOpenSource,
  children,
}: {
  content: string;
  sources: ApiSourceSummary[] | undefined;
  onOpenSource: (sourceId: string) => void;
  children: ReactNode;
}) {
  const cited = useMemo(
    // Only the `source_id:` line of a pasted search hit (fallback answers) goes: it is for the model.
    () => citeText(content.replace(/^source_id: (?:src|chk):\S+$/gm, ''), citedSources(content, sources)),
    [content, sources],
  );
  return (
    <article aria-label="Answer">
      <CitedAnswer cited={cited} footer={children} onOpenSource={onOpenSource} />
    </article>
  );
}

function ToolCallRow({ toolCall }: { toolCall: ApiAgentToolCall }) {
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    setExpanded(false);
  }, [toolCall]);

  const summary = `${toolCall.tool_name} · ${toolCall.status} · ${Math.round(toolCall.duration_ms)}ms`;

  return (
    <div className="agent-tool-call-row">
      <button className="agent-tool-toggle" onClick={() => setExpanded((value) => !value)} type="button">
        <span>{expanded ? '▾' : '›'}</span>
        <span>{summary}</span>
      </button>
      {expanded ? (
        <div className="agent-tool-panel">
          <div className="agent-tool-block">
            <p>input</p>
            <pre>{JSON.stringify(toolCall.input, null, 2)}</pre>
          </div>
          <div className="agent-tool-block">
            <p>output</p>
            <pre>{toolCall.output}</pre>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function TracePanel({ trace }: { trace: ApiAgentTrace }) {
  return (
    <aside className="agent-trace-panel">
      <h3>Trace</h3>
      <div className="agent-trace-kv">Iterations: {trace.iterations}</div>
      <div className="agent-trace-kv">Model: {trace.model || '--'}</div>
      <div className="agent-trace-kv">Latency: {(trace.total_latency_ms / 1000).toFixed(1)} s</div>
      <div className="agent-trace-kv">{stopReasonText(trace.stopped_reason)}</div>
      <div className="agent-trace-kv">Tool calls: {trace.tool_calls.length}</div>
      {trace.warnings.length > 0 ? (
        <div className="agent-trace-warning-list">
          {trace.warnings.map((warning) => (
            <div key={warning} className="agent-trace-warning-item">
              {warning}
            </div>
          ))}
        </div>
      ) : null}
    </aside>
  );
}

type AgentViewProps = {
  // The selected model cannot call tools: the user has to pick another.
  onModelRefused: () => void;
};

export function AgentView({ onModelRefused }: AgentViewProps) {
  const [messages, setMessages] = useState<AgentMessage[]>([]);
  const [query, setQuery] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [openSource, setOpenSource] = useState<string | null>(null);
  const { data: sources } = useSources();
  const openTitle = sources?.find(({ id }) => id === openSource)?.title;

  const latestTrace = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      if (messages[i].role === 'assistant' && messages[i].trace) {
        return messages[i].trace;
      }
    }
    return null;
  }, [messages]);

  const handleSubmit = async () => {
    const trimmed = query.trim();
    if (!trimmed || isLoading) {
      return;
    }

    const userMessage: AgentMessage = {
      id: `agent-user-${Date.now()}`,
      role: 'user',
      content: trimmed,
    };
    setQuery('');
    setMessages((prev) => [...prev, userMessage]);
    setIsLoading(true);

    try {
      // Single-shot: the agent sees only this task (the server runs each one on its own).
      const response: ApiAgentResponse = await sendAgent(trimmed);
      if (response.model) {
        saveToStorage(AGENT_MODEL_STORAGE_KEY, response.model);
      }
      const assistantMessage: AgentMessage = {
        id: `agent-assistant-${Date.now()}`,
        role: 'assistant',
        content: response.answer,
        trace: response.trace,
        error: response.error,
      };
      setMessages((prev) => [...prev, assistantMessage]);
    } catch (error) {
      // 409: the selected model cannot call tools. Say so and open the picker; never switch.
      const needsModel = error instanceof ApiError && error.status === 409;
      const message = needsModel ? error.detail : `Agent request failed: ${String(error)}`;
      if (needsModel) {
        onModelRefused();
      }
      setMessages((prev) => [
        ...prev,
        {
          id: `agent-error-${Date.now()}`,
          role: 'assistant',
          content: message,
          trace: null,
          error: needsModel ? null : String(error),
        },
      ]);
    } finally {
      setIsLoading(false);
    }
  };


  return (
    <section className="agent-view">
      <div className="agent-main-column">
        <div className="agent-task-header">
          <h1 className="agent-task-title">Tasks</h1>
          <div className="agent-task-subtitle">
            Plans, runs tools, then answers from what they return. Each task runs on its own: the
            agent does not see earlier tasks.
          </div>
        </div>
        <div className="thread-body">
          {messages.length === 0 ? (
            <div className="thread-empty-state">
              <h2 className="question">Describe a task with more than one step</h2>
              <ul className="examples">
                {agentExamples(sources ?? []).map((example) => (
                  <li key={example}>
                    <button onClick={() => setQuery(example)} type="button">
                      {example}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {messages.map((message) => (
            message.role === 'assistant' ? (
              <TaskAnswer content={message.content} key={message.id} onOpenSource={setOpenSource} sources={sources}>
                {message.trace?.stopped_reason && message.trace.stopped_reason !== 'final_answer' ? (
                  <div className="agent-error-line">{stopReasonText(message.trace.stopped_reason)}</div>
                ) : null}
                {message.error ? <div className="agent-error-line">{message.error}</div> : null}
                {message.trace ? (
                  <div className="agent-tool-call-list">
                    {message.trace.tool_calls.map((toolCall, index) => (
                      <ToolCallRow key={`${message.id}-${toolCall.tool_name}-${index}`} toolCall={toolCall} />
                    ))}
                  </div>
                ) : null}
              </TaskAnswer>
            ) : (
              <h2 className="question" key={message.id}>
                {message.content}
              </h2>
            )
          ))}

          {isLoading ? (
            <div className="thread-thinking" aria-live="polite">
              <span>Agent reasoning</span>
              <span className="thread-thinking-dots" aria-hidden="true">
                <span>.</span>
                <span>.</span>
                <span>.</span>
              </span>
            </div>
          ) : null}
        </div>

        <QuestionBox
          isLoading={isLoading}
          label="Describe a task"
          onChange={setQuery}
          onSubmit={() => void handleSubmit()}
          placeholder="Describe a task involving papers, files, or experiments…"
          submitLabel="Run task"
          value={query}
        />
      </div>

      {openSource ? (
        <SourcePanel onClose={() => setOpenSource(null)} sourceId={openSource} title={openTitle && displayTitle(openTitle)} />
      ) : (
        <div className="agent-trace-column">
          {latestTrace ? (
            <TracePanel trace={latestTrace} />
          ) : (
            <aside className="agent-trace-panel is-empty">
              <h3>Trace</h3>
              <p>Run the agent to see iterations, tool calls, and stop reason.</p>
            </aside>
          )}
        </div>
      )}
    </section>
  );
}
