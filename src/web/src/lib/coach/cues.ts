/**
 * 教練口吻的提示（ROY-781／782，12/13 Boss 定案）：一條規則一句「要改時怎麼講」和一句「做到時怎麼誇」。
 * - 用健身教練的話、字要簡單，不放秒數和角度（數字只留在「進階」）。
 * - 同一份表給即時頁（前端規則的代號，例如 slow_lower）和總結頁（後端規則的代號，例如 eccentric_fast）用。
 * - 依動作分開，因為同一個代號在不同動作講法不同（例如 trunk_swing 在彎舉和划船）。
 * - 中文改寫自各動作 rules.json 的中文訊息（出處見 docs/standards/form_standards.md）；英文用最簡單的字。
 * - live（ROY-796，Boss 12/14）：即時頁做錯那一下講的那一句，一定要「錯在哪＋怎麼改」（例：「手肘往前跑了，夾緊身體再舉」），
 *   中文用逗號分兩段、英文分兩句；Coach G 的泡泡和預錄語音（cueVoice.ts）都用這句。fix 照舊給總結頁和長句用。
 * prototype 用；正式版之前 Boss 會再看一次用詞。
 */
export type Lang = 'zh' | 'en'
export type Cue = { fix: Record<Lang, string>; good: Record<Lang, string>; live: Record<Lang, string> }

const c = (fixZh: string, fixEn: string, goodZh: string, goodEn: string, liveZh: string, liveEn: string): Cue => ({
  fix: { zh: fixZh, en: fixEn },
  good: { zh: goodZh, en: goodEn },
  live: { zh: liveZh, en: liveEn },
})

const slowLower = c('放下時慢一點，控制住', 'Lower it slowly', '放下的速度控制得很好', 'Nice slow lowering', '放下太快了，慢慢放、控制住', 'You dropped it too fast. Lower it slowly')

// 徒手三個動作（ROY-785 PR4）：中文改寫自各自 rules.json 的 message（docs/standards/<動作>.md）。前端規則（exercises.ts）和對到的後端規則講同一句。
const squatDepth = c('再蹲深一點，大腿蹲到接近和地面平行', 'Squat deeper, thighs close to level', '蹲得夠深', 'Good depth', '蹲得不夠深，屁股再往下坐到大腿接近平', 'Not deep enough. Sit down until your thighs are close to level')
const squatLean = c('挺胸，上身不要倒太前面', "Chest up, don't fold forward", '胸口挺得很好', 'Chest stayed up', '上身往前倒太多了，挺胸再往下蹲', 'You leaned too far forward. Keep your chest up as you squat')
const squatShin = c('蹲到底時，上身和小腿保持平行', 'Line your torso up with your shins', '上身和小腿角度很一致', 'Torso and shins in line', '上身和小腿沒有平行，蹲到底時上身跟著小腿斜', 'Your torso and shins were out of line. Lean your torso the same way as your shins')
const squatHips = c('起身時屁股和胸口一起上來', 'Hips and chest up together', '起身很順', 'Smooth stand-up', '屁股先起來了，屁股和胸口一起上', 'Your hips came up first. Raise hips and chest together')
const wallBend = c('手肘再彎深一點，胸口更靠近牆', 'Bend deeper, chest closer to the wall', '每下都彎得夠深', 'Deep bend every rep', '手肘彎不夠，胸口再靠近牆一點', "Your elbows didn't bend enough. Bring your chest closer to the wall")
const wallLine = c('頭到腳跟保持一直線', 'Keep a straight line from head to heels', '身體很直', 'Body stayed straight', '身體沒成一直線，肚子收緊、屁股不要塌或翹', 'Your body broke the line. Tighten your belly and keep your hips in line')
const lungeDepth = c('再蹲低一點，前腿大腿接近和地面平行', 'Lower until your front thigh is level', '蹲得夠低', 'Good depth', '蹲得不夠低，再往下蹲到前腿大腿接近平', 'Not low enough. Sink until your front thigh is close to level')
const lungeLean = c('挺胸，上身保持直立', 'Chest up, stay tall', '上身站得很直', 'Stayed tall', '上身往前倒了，挺胸、上身直直往下', 'You leaned forward. Chest up and stay tall as you lower')
const lungeKnee = c('前膝不要往前推太多，小腿接近直立', "Don't push the front knee too far forward", '前腿小腿很穩', 'Front shin upright', '前膝往前推太多了，直直往下蹲、小腿站直', 'Your front knee went too far forward. Sink straight down and keep your shin upright')

export const CUES: Record<string, Record<string, Cue>> = {
  bicep_curl: {
    upper_arm_swing: c('手肘貼緊身體，不要往前甩', 'Keep your elbows at your sides', '上臂很穩', 'Arms stayed steady', '手肘往前跑了，夾緊身體再舉', 'Your elbow drifted forward. Pin it to your side'),
    trunk_swing: c('身體站穩，只動手肘', 'Keep your body still', '身體很穩', 'Body stayed still', '身體在晃，站穩只動手肘', 'Your body swung. Stand still and move only your elbow'),
    elbow_flare: c('手肘夾緊，不要往外開', 'Keep your elbows in', '手肘夾得很緊', 'Elbows stayed in', '手肘往外開了，夾緊再舉', 'Your elbows flared out. Keep them in'),
    eccentric_fast: slowLower,
    // 前端即時規則
    reach_top: c('再往上彎一點，彎到底', 'Curl all the way up', '每下都彎到頂', 'Full curl every time', '沒彎到頂，再往上彎到底', 'You stopped short of the top. Curl all the way up'),
    reach_bottom: c('放到底，手臂伸直', 'Lower all the way down', '每下都放到底', 'Full range every time', '沒放到底，手臂放直再彎', "You didn't go all the way down. Straighten your arm first"),
    upper_arm_still: c('手肘貼緊身體，不要往前甩', 'Keep your elbows at your sides', '上臂很穩', 'Arms stayed steady', '手肘往前跑了，夾緊身體再舉', 'Your elbow drifted forward. Pin it to your side'),
    body_still: c('身體站穩，只動手肘', 'Keep your body still', '身體很穩', 'Body stayed still', '身體在晃，站穩只動手肘', 'Your body swung. Stand still and move only your elbow'),
    slow_lower: slowLower,
  },
  shoulder_press: {
    no_lockout: c('推到頭頂，手臂伸直', 'Push all the way up', '每下都推到頂', 'Full push every time', '沒推到頂，推到手臂伸直', 'You stopped short of the top. Press until your arms are straight'),
    uneven_arms: c('兩手一起推，高度一樣', 'Push both arms evenly', '兩手推得很平均', 'Both arms even', '兩手高度不一樣，兩手一起推', 'Your arms were uneven. Push both together'),
    lean_back: c('收緊肚子，身體不要往後仰', "Tight core, don't lean back", '身體站得很直', 'Stood tall', '身體往後仰了，收緊肚子站直再推', 'You leaned back. Tighten your core and stand tall'),
    drift_forward: c('啞鈴推到肩膀正上方', 'Press straight up', '推的方向很正', 'Straight press', '啞鈴往前跑了，推到肩膀正上方', 'The weights drifted forward. Press straight up'),
    lockout: c('推到頭頂，手臂伸直', 'Push all the way up', '每下都推到頂', 'Full push every time', '沒推到頂，推到手臂伸直', 'You stopped short of the top. Press until your arms are straight'),
    reach_shoulder: c('放回肩膀的高度', 'Lower to your shoulders', '每下都放回肩膀', 'Full range every time', '沒放回肩膀，放到肩膀高再推', "You didn't come back down. Lower to your shoulders"),
    no_lean_back: c('收緊肚子，身體不要往後仰', "Tight core, don't lean back", '身體站得很直', 'Stood tall', '身體往後仰了，收緊肚子站直再推', 'You leaned back. Tighten your core and stand tall'),
    slow_lower: slowLower,
  },
  lateral_raise: {
    raise_too_high: c('舉到肩膀高就好', 'Stop at shoulder height', '高度剛剛好', 'Just the right height', '舉太高了，到肩膀高就停', 'Too high. Stop at shoulder height'),
    shrug: c('肩膀放鬆往下，不要聳肩', 'Relax your shoulders down', '肩膀很放鬆', 'Shoulders relaxed', '聳肩了，肩膀放鬆往下', 'You shrugged. Relax your shoulders down'),
    momentum: c('身體不要晃，慢慢舉', 'No swinging, lift slowly', '動作很穩，沒有借力', 'Smooth, no swinging', '身體在甩，站穩慢慢舉', 'You swung your body. Stand still and lift slowly'),
    elbow_bend_changes: c('手肘保持一點點彎，不要邊舉邊彎', 'Keep the same small bend', '手肘角度很固定', 'Steady elbows', '手肘邊舉邊彎，保持一點點彎就好', 'Your elbow bend changed. Keep the same small bend'),
    shoulder_height: c('再舉高一點，舉到肩膀高', 'Lift to shoulder height', '每下都舉到肩膀高', 'Good height every time', '舉得不夠高，舉到肩膀高', 'Too low. Lift to shoulder height'),
    not_too_high: c('舉到肩膀高就好', 'Stop at shoulder height', '高度剛剛好', 'Just the right height', '舉太高了，到肩膀高就停', 'Too high. Stop at shoulder height'),
    no_momentum: c('身體不要晃，慢慢舉', 'No swinging, lift slowly', '動作很穩，沒有借力', 'Smooth, no swinging', '身體在甩，站穩慢慢舉', 'You swung your body. Stand still and lift slowly'),
    slow_lower: slowLower,
  },
  goblet_squat: {
    depth_shallow: c('再蹲深一點，大腿蹲到跟地面差不多平', 'Squat a bit deeper', '蹲得很深', 'Good depth', '蹲得不夠深，再往下坐一點', 'Not deep enough. Sit a little lower'),
    trunk_lean: c('挺胸，啞鈴貼在胸前', 'Chest up, keep the weight close', '胸口挺得很好', 'Chest stayed up', '上身往前倒了，挺胸、啞鈴貼胸口', 'You leaned forward. Chest up, keep the weight close'),
    hip_rise_first: c('起身時屁股和胸口一起上來', 'Hips and chest up together', '起身很順', 'Smooth stand-up', '屁股先起來了，屁股和胸口一起上', 'Your hips came up first. Raise hips and chest together'),
    depth: c('再蹲深一點，大腿蹲到跟地面差不多平', 'Squat a bit deeper', '蹲得很深', 'Good depth', '蹲得不夠深，再往下坐一點', 'Not deep enough. Sit a little lower'),
    chest_up: c('挺胸，啞鈴貼在胸前', 'Chest up, keep the weight close', '胸口挺得很好', 'Chest stayed up', '上身往前倒了，挺胸、啞鈴貼胸口', 'You leaned forward. Chest up, keep the weight close'),
    slow_descent: c('蹲下時慢一點，控制住', 'Squat down slowly', '蹲下的速度控制得很好', 'Nice slow squat', '蹲太快了，慢慢往下蹲', 'You dropped too fast. Squat down slowly'),
  },
  bent_over_row: {
    torso_upright: c('上身再往前彎一點', 'Lean forward a bit more', '上身角度很好', 'Good body angle', '上身太直了，再往前彎一點', 'Too upright. Lean forward a bit more'),
    trunk_swing: c('上身固定，只動手臂', 'Keep your body still, move your arms', '上身很穩', 'Body stayed still', '上身在晃，固定住只動手臂', 'Your body moved. Keep it still and move only your arms'),
    short_pull: c('手肘再拉高一點，啞鈴靠到肋骨', 'Pull your elbows higher', '每下都拉到位', 'Full pull every time', '沒拉到位，手肘再往後拉到底', 'You stopped short. Pull your elbow all the way back'),
    shrug: c('肩膀往下，不要聳肩', "Shoulders down, don't shrug", '肩膀很放鬆', 'Shoulders relaxed', '聳肩了，肩膀往下', 'You shrugged. Keep your shoulders down'),
    full_pull: c('手肘再拉高一點，啞鈴靠到肋骨', 'Pull your elbows higher', '每下都拉到位', 'Full pull every time', '沒拉到位，手肘再往後拉到底', 'You stopped short. Pull your elbow all the way back'),
    torso_stable: c('上身固定，只動手臂', 'Keep your body still, move your arms', '上身很穩', 'Body stayed still', '上身在晃，固定住只動手臂', 'Your body moved. Keep it still and move only your arms'),
    slow_lower: slowLower,
  },
  // 深蹲的膝蓋內夾只有正面拍才判（後端），即時頁不判，留給總結頁和整組總結用
  squat: {
    depth_shallow: squatDepth,
    trunk_lean: squatLean,
    trunk_shin_parallel: squatShin,
    hip_rise_first: squatHips,
    knee_valgus: c('膝蓋不要往內夾', 'Keep your knees from caving in', '膝蓋方向很穩', 'Knees stayed in line', '膝蓋往內夾了，蹲的時候膝蓋往外推', 'Your knees caved in. Push them out as you squat'),
    // 前端即時規則
    depth: squatDepth,
    chest_up: squatLean,
    shin_parallel: squatShin,
    hips_with_chest: squatHips,
  },
  wall_push_up: {
    shallow_bend: wallBend,
    body_line_break: wallLine,
    // 前端即時規則
    bend_enough: wallBend,
    body_straight: wallLine,
  },
  lunge: {
    lunge_depth: lungeDepth,
    trunk_lean: lungeLean,
    front_knee_forward: lungeKnee,
    // 前端即時規則
    lunge_low: lungeDepth,
    chest_up: lungeLean,
    shin_upright: lungeKnee,
  },
}

/** 找不到對照時回 null，呼叫端自己決定怎麼退（不要露出代號）。 */
export function cueFor(exercise: string, ruleId: string): Cue | null {
  return CUES[exercise]?.[ruleId] ?? null
}

type Line = Record<Lang, string>
const l = (zh: string, en: string): Line => ({ zh, en })

const whySlow = l('放慢才練得到肌肉，關節也比較不容易受傷', 'Lowering slowly works the muscle and protects your joints')
/**
 * 為什麼要改（ROY-796 C）：細節裡「錯在哪／為什麼／怎麼改」的「為什麼」。固定句、不寫數字；只顯示、不念。
 * 只列即時頁的前端規則（exercises.ts 的 checks）。
 */
export const WHY: Record<string, Partial<Record<string, Line>>> = {
  bicep_curl: {
    reach_top: l('彎到頂，二頭肌才會收縮到最緊', 'Curling all the way up gives your biceps a full squeeze'),
    reach_bottom: l('放到底，每一下才是完整的一下', 'Going all the way down makes every rep a full rep'),
    upper_arm_still: l('手肘往前跑就變成肩膀在出力，二頭肌練不到', 'When the elbow drifts, your shoulder takes over the work'),
    body_still: l('身體一晃就是在借力，二頭肌反而偷懶', 'Swinging your body steals the work from your biceps'),
    slow_lower: whySlow,
  },
  shoulder_press: {
    lockout: l('推到頂，整個肩膀才用到力', 'Pressing all the way up works the whole shoulder'),
    reach_shoulder: l('放回肩膀高，動作幅度才完整', 'Coming back to your shoulders keeps the full range'),
    no_lean_back: l('往後仰會把壓力丟給下背，容易受傷', 'Leaning back loads your lower back and can hurt it'),
    slow_lower: whySlow,
  },
  lateral_raise: {
    shoulder_height: l('舉到肩膀高，肩膀側邊才練得到', 'Lifting to shoulder height trains the side of your shoulder'),
    not_too_high: l('舉太高會換成斜方肌出力，肩膀也容易卡住', 'Going too high shifts the work to your traps and can pinch the shoulder'),
    no_momentum: l('用身體甩上去，肩膀就沒在出力', 'Swinging the weight up takes the work off your shoulders'),
    slow_lower: whySlow,
  },
  goblet_squat: {
    depth: l('蹲夠深，臀部和大腿才練得到', 'Squatting deep enough trains your glutes and thighs'),
    chest_up: l('上身往前倒會把壓力丟給下背', 'Leaning forward puts the load on your lower back'),
    slow_descent: l('慢慢蹲才控制得住，膝蓋也比較安全', 'Squatting down slowly keeps you in control and protects your knees'),
  },
  bent_over_row: {
    full_pull: l('拉到底，背部肌肉才會收緊', 'Pulling all the way back squeezes your back muscles'),
    torso_stable: l('上身一晃就是在借力，背也容易受傷', 'Moving your body steals the work and strains your back'),
    slow_lower: whySlow,
  },
  squat: {
    depth: l('蹲夠深，臀部和大腿才練得到', 'Squatting deep enough trains your glutes and thighs'),
    chest_up: l('上身倒太前面，重心會跑掉，也比較難站起來', 'Folding forward shifts your balance and makes standing up harder'),
    shin_parallel: l('上身和小腿平行，重心才會穩穩落在腳的中間', 'With your torso and shins lined up, your weight stays over the middle of your feet'),
    hips_with_chest: l('屁股先起來，上身就變成往前彎，大腿反而少出力', 'When your hips rise first, you fold forward and your thighs do less of the work'),
  },
  wall_push_up: {
    bend_enough: l('彎得夠深，胸口和手臂才練得到', 'Bending deep enough works your chest and arms'),
    body_straight: l('身體打直，肚子才會一起出力，動作也比較穩', 'A straight body keeps your belly working and the move steady'),
  },
  lunge: {
    lunge_low: l('蹲夠低，前腿的大腿和臀部才練得到', 'Going low enough trains your front thigh and glutes'),
    chest_up: l('上身挺直，重心才會穩在兩腳中間', 'Staying tall keeps your weight centered between your feet'),
    shin_upright: l('前膝推太前面，壓力會集中在膝蓋', 'Pushing the front knee too far forward puts the load on your knee'),
  },
}

/**
 * 做到一半的提醒（ROY-796 A）：live 句的短版，放在泡泡下面的小字，只顯示、不出聲（不和建議句搶）。
 * 只有做到一半就看得出來的規則（engine 的 isMidCheck）。
 */
export const MID: Record<string, Partial<Record<string, Line>>> = {
  bicep_curl: { upper_arm_still: l('手肘別往前跑', 'Elbow back to your side'), body_still: l('身體別晃', 'Keep your body still') },
  shoulder_press: { no_lean_back: l('別往後仰', "Don't lean back") },
  lateral_raise: { not_too_high: l('到肩膀高就停', 'Stop at shoulder height'), no_momentum: l('身體別甩', "Don't swing") },
  goblet_squat: { chest_up: l('胸口挺起來', 'Chest up') },
  bent_over_row: { torso_stable: l('上身別晃', 'Keep your body still') },
  squat: { chest_up: l('胸口挺起來', 'Chest up') },
  wall_push_up: { body_straight: l('身體打直', 'Body straight') },
  lunge: { chest_up: l('上身挺直', 'Stay tall') },
}

/**
 * 整組趨勢的句子（ROY-796 C）：泡泡講、要念（語音第 2 批，`trend.<key>.<gentle|firm>`）。不寫數字（「三下」用國字）。
 * gentle 給新手（沒填背景也算新手），firm 給中階以上。key：趨勢種類，深蹲的「越做越快」另外一句（faster_squat）。
 */
export const TRENDS: Record<string, { gentle: Line; firm: Line }> = {
  faster: {
    firm: l('最近三下放得越來越快，下一下數兩拍再放', 'Your last three reps came down faster and faster. Count two on the way down'),
    gentle: l('最近放得有點快，下一下慢慢放就好', "You're lowering a bit faster lately. Take the next one slow"),
  },
  faster_squat: {
    firm: l('最近三下蹲得越來越快，下一下數兩拍再蹲', 'Your last three squats went down faster and faster. Count two on the way down'),
    gentle: l('最近蹲得有點快，下一下慢慢蹲就好', "You're squatting down a bit faster lately. Take the next one slow"),
  },
  swing: {
    firm: l('最近三下越來越借力，下一下站穩、只動手臂', "You've been swinging more each rep. Brace and move only your arms"),
    gentle: l('動作開始有點晃，累了可以休息一下', "It's getting a bit swingy. Rest if you're tired"),
  },
  shrink: {
    firm: l('最近三下幅度越來越小，下一下做完整', 'Your range has been shrinking. Go all the way on the next one'),
    gentle: l('幅度變小了一點，慢慢做完整就好', 'The range is getting a little smaller. Take it slow and go all the way'),
  },
  uneven: {
    firm: l('左右不平均，兩邊一起動', 'Your sides are uneven. Move both together'),
    gentle: l('左右有點不一樣，兩邊一起慢慢動', 'Your sides look a little different. Move both together, nice and slow'),
  },
}

/** 有傷病（Profile）時，這組第一次糾正或講趨勢加在句子後面（ROY-796 C）：只顯示、不念。 */
export const CARE_TAIL: Line = l('{text}。不舒服就停', '{text}. Stop if it hurts')

/**
 * 整組總結的語音（ROY-796 C，語音第 2 批）：泡泡那句有數字（計入幾下、幾下有），語音念不寫數字的版本。
 * top：要改最多下的那條規則（後端規則的「要改時怎麼講」）；ok：每一下都過關。
 */
export const SET_VOICE = { ok: l('這組每一下都過關，休息一下', 'Every rep in this set passed. Take a rest'), top: l('這組最常要改的是：{fix}', 'The thing to fix most in this set: {fix}') }

/** 連續做對越多下，稱讚越強（ROY-781：英文、最簡單的字）。streak 從 1 起算。 */
export const PRAISE_TIERS = [
  { from: 8, word: 'Perfect' },
  { from: 5, word: 'Great' },
  { from: 3, word: 'Nice' },
  { from: 1, word: 'Good' },
] as const
export type PraiseWord = (typeof PRAISE_TIERS)[number]['word']

export function praiseFor(streak: number): PraiseWord | null {
  if (streak < 1) return null
  return PRAISE_TIERS.find((t) => streak >= t.from)?.word ?? null
}
