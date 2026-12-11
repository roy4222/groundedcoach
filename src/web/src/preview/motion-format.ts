/**
 * 動作檔（motions/<id>.json）的格式。格式說明正本是 motions/README.md 與 motions/motion.schema.json；
 * schema 檔由這裡的 motionSchema 匯出（src/web/scripts/export-motion-schema.ts），不要手改。
 *
 * 這個檔也會被 Node 直接執行（匯出腳本），所以 import 要寫副檔名、只能用可以直接拿掉的型別語法。
 */
import { z } from 'zod';
import { JOINT_NAMES } from './joints.ts';

/** 一個動作檔最多幾個位元組（UTF-8）。ROY-598 9A：每個動作小於 5 KB。 */
export const MAX_MOTION_BYTES = 5120;

const id = z.string().regex(/^[a-z][a-z0-9_]*$/);
const bilingual = z.strictObject({ en: z.string().min(1), zh: z.string().min(1) }).meta({ id: 'motion_bilingual' });
const degrees = z.number().int().min(-180).max(180);

/** 只列有動的關節：`[x, y, z]` 歐拉角（整數度、XYZ 順序），相對站姿。 */
export const jointAnglesSchema = z
  .partialRecord(z.enum(JOINT_NAMES), z.tuple([degrees, degrees, degrees]))
  .describe('Only joints that move. [x, y, z] Euler angles in integer degrees, XYZ order, relative to the rest pose.');

const keyframe = z.strictObject({
  phase: z.number().min(0).lt(1).describe('Progress through one rep, 0 <= phase < 1.'),
  joints: jointAnglesSchema,
});

const keyframes = z
  .array(keyframe)
  .min(2)
  .describe('First phase is 0, phases strictly increase; the last keyframe blends back into the first at phase 1.')
  .superRefine((frames, ctx) => {
    if (frames[0]?.phase !== 0) ctx.addIssue({ code: 'custom', message: 'the first keyframe must have phase 0', path: [0, 'phase'] });
    frames.forEach((frame, i) => {
      if (i > 0 && frame.phase <= frames[i - 1].phase)
        ctx.addIssue({ code: 'custom', message: 'phases must strictly increase', path: [i, 'phase'] });
    });
  })
  // 有 id 的片段在 schema 檔裡放進 $defs，正確版和 errors[] 共用一份；id 加 motion_ 免得跟 contracts 的撞名。
  .meta({ id: 'motion_keyframes' });

/**
 * 常見錯誤版（ROY-653）：正確版的關鍵姿勢＋覆寫表＋要標紅的關節＋對應的規則。
 * `overrides` 裡出現過的關節整個循環都改照覆寫表走（在某個覆寫姿勢沒列＝那裡是站姿），其他關節照正確版。
 */
const motionError = z
  .strictObject({
    id: id.describe('Error id, used by setMode("error", id).'),
    rule_id: id.describe('The backend form-check rule this mistake breaks: a form_checks[].id in src/groundedcoach/exercises/<motion id>/rules.json.'),
    name: bilingual,
    highlight: z
      .array(z.enum(JOINT_NAMES))
      .min(1)
      .describe("Joints drawn red: the body part hanging from each joint (left_shoulder = the left upper arm)."),
    overrides: keyframes,
  })
  .describe('Joints listed anywhere in overrides follow the overrides for the whole loop; other joints follow the correct keyframes.');

/** 拿什麼、怎麼拿。goblet（ROY-641）：雙手在胸前捧一個直立啞鈴（高腳杯深蹲），hands 要是 both。 */
const propSchema = z
  .strictObject({
    kind: z.literal('dumbbell'),
    hands: z.enum(['both', 'left', 'right']),
    grip: z.enum(['supinated', 'neutral', 'pronated', 'goblet']),
  })
  .refine((prop) => prop.grip !== 'goblet' || prop.hands === 'both', {
    message: 'grip goblet holds one dumbbell with both hands: hands must be both',
    path: ['hands'],
  });

export const motionSchema = z
  .strictObject({
    $schema: z.string().optional(),
    id: id.describe('Motion id; the file name is <id>.json.'),
    name: bilingual,
    source: z
      .strictObject({ url: z.url({ protocol: /^https?$/ }), read_at: z.iso.date() })
      .describe('Where the form comes from; same {url, read_at} shape as the standards sources.'),
    loop_sec: z.number().positive().max(60).describe('Seconds for one rep (phase 0 to 1).'),
    prop: propSchema
      .nullable()
      .describe('What the figure holds and how; null = nothing. grip goblet = one upright dumbbell held at the chest with both hands.'),
    keyframes,
    errors: z
      .array(motionError)
      .describe('Common-mistake versions: the correct keyframes with some joints overridden and marked red.')
      .superRefine((errors, ctx) => {
        errors.forEach((error, i) => {
          if (errors.findIndex((other) => other.id === error.id) !== i)
            ctx.addIssue({ code: 'custom', message: `duplicate error id ${error.id}`, path: [i, 'id'] });
        });
      }),
  })
  .meta({
    title: 'GroundedCoach motion file',
    description: `Key poses of one exercise for the 3D figure. Files must also be at most ${MAX_MOTION_BYTES} bytes (checked by parseMotion, not expressible here).`,
  });

export type Motion = z.infer<typeof motionSchema>;
export type Keyframe = z.infer<typeof keyframe>;
export type JointAngles = z.infer<typeof jointAnglesSchema>;
export type MotionError = z.infer<typeof motionError>;

/** 動作檔不合格式。`message` 列出每個問題和它在檔案裡的位置。 */
export class MotionFormatError extends Error {
  name = 'MotionFormatError';
}

/** 讀一個動作檔的原文（要原文才量得到位元組數）；不合格式就丟 MotionFormatError。 */
export function parseMotion(text: string): Motion {
  const bytes = new TextEncoder().encode(text).length;
  if (bytes > MAX_MOTION_BYTES) throw new MotionFormatError(`動作檔 ${bytes} 位元組，超過上限 ${MAX_MOTION_BYTES}`);
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch (err) {
    throw new MotionFormatError(`動作檔不是合法的 JSON：${(err as Error).message}`);
  }
  const parsed = motionSchema.safeParse(data);
  if (!parsed.success) throw new MotionFormatError(`動作檔格式不對：\n${z.prettifyError(parsed.error)}`);
  return parsed.data;
}

/**
 * 每個常見錯誤版的 `rule_id` 都要是這個動作真的有的規則（後端 src/groundedcoach/exercises/<id>/rules.json 的
 * form_checks[].id）；對不到就丟 MotionFormatError。格式本身管不到別的檔，所以另外檢查（playback.test.ts 對每個動作檔跑）。
 */
export function checkErrorRules(motion: Pick<Motion, 'id' | 'errors'>, ruleIds: Iterable<string>): void {
  const known = new Set(ruleIds);
  const unknown = motion.errors.filter((error) => !known.has(error.rule_id));
  if (unknown.length === 0) return;
  const listed = unknown.map((error) => `${error.id}（rule_id: ${error.rule_id}）`).join('、');
  throw new MotionFormatError(
    `${motion.id} 的常見錯誤版對不到規則：${listed}；這個動作的規則只有 ${[...known].join('、') || '（沒有）'}`,
  );
}

/** 格式匯出成 JSON Schema（motions/motion.schema.json 的內容）。 */
export function motionJsonSchema(): Record<string, unknown> {
  return z.toJSONSchema(motionSchema, {
    target: 'draft-2020-12',
    override: ({ zodSchema, jsonSchema }) => {
      // refine 匯不出來：「goblet 只能配 hands both」另外寫成 if／then，編輯器才會標錯。
      if (zodSchema === propSchema) {
        jsonSchema.if = { properties: { grip: { const: 'goblet' } }, required: ['grip'] };
        jsonSchema.then = { properties: { hands: { const: 'both' } } };
      }
    },
  });
}
