import { evaluationScoreLevel as scoreLevel } from './evaluationScore';
import styles from './centres.module.css';

/** Show a synthetic preview score with its display threshold. */
export function EvaluationScoreBadge({ value }: { value: number }) {
  const level = scoreLevel(value);
  return (
    <span className={styles.scoreCell} data-level={level}>
      <span className={styles.scoreDot} data-level={level} aria-hidden />
      {value.toFixed(2)}
    </span>
  );
}
