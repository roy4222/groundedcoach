/**
 * 挑常見錯誤版。這個檔只 import 型別，元件可以靜態 import（不會把 three 或 zod 拉進初始包）。
 */
import type { Motion, MotionError } from './motion-format';

/** 照 `errorId` 挑錯誤版：先比 errors[].id，再比 rule_id；不給就第一個。找不到回 null。 */
export function pickError(motion: Pick<Motion, 'errors'>, errorId?: string): MotionError | null {
  if (errorId === undefined) return motion.errors[0] ?? null;
  return motion.errors.find((e) => e.id === errorId) ?? motion.errors.find((e) => e.rule_id === errorId) ?? null;
}
