/** Classify synthetic preview scores for badges and trace rows; no backend quality gate. */
export function evaluationScoreLevel(score: number): 'pass' | 'warn' | 'fail' {
  if (score >= 0.8) {
    return 'pass';
  }
  if (score >= 0.6) {
    return 'warn';
  }
  return 'fail';
}
