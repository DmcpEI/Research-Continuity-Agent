import { Icon } from '../Icon';

type QueryTraceProps = {
  trace: Record<string, unknown> | null;
};

type Stage = { name: string; duration_ms: number; hit_count?: unknown };

const STAGE_NAMES: Record<string, string> = {
  follow_up: 'Read the question with the ones before it',
  runs: 'Read what you ask of your runs',
  llm_rewrite: 'Added search words',
  vector_search: 'Searched by meaning',
  graph_search: 'Searched by words',
  score_merge: 'Combined both searches',
  expand_sources: 'Added the papers they come from',
  cross_encoder_rerank: 'Ranked against the question',
  llm_generate: 'Wrote the answer',
  facts_check: 'Checked what the answer gives',
};

const seconds = (ms: number) => `${(ms / 1000).toFixed(1)} s`;

/** How long an answer took and what RCA did for it. The trace is outside data: check its shape. */
export function QueryTrace({ trace }: QueryTraceProps) {
  const stages = (Array.isArray(trace?.stages) ? trace.stages : []).filter(
    (stage): stage is Stage => typeof stage?.name === 'string' && typeof stage?.duration_ms === 'number',
  );
  if (stages.length === 0) {
    return null;
  }
  const total =
    typeof trace?.total_latency_ms === 'number'
      ? trace.total_latency_ms
      : stages.reduce((sum, { duration_ms: ms }) => sum + ms, 0);
  return (
    <details className="trace">
      <summary className="text-button">
        {`${seconds(total)}, how it was found`}
        <Icon name="down" />
      </summary>
      <table>
        <tbody>
          {stages.map(({ name, duration_ms: ms, hit_count: hits }, index) => (
            <tr key={index}>
              <th scope="row">{STAGE_NAMES[name] ?? name.replace(/_/g, ' ')}</th>
              <td>{typeof hits === 'number' && hits > 0 ? `${hits} passage${hits === 1 ? '' : 's'}` : ''}</td>
              <td>{seconds(ms)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}
