import { useEffect, useMemo, useRef, useState } from 'react'
import { DayPicker as GregorianDayPicker } from 'react-day-picker'
import { DayPicker as EthiopicDayPicker } from 'react-day-picker/ethiopic'
import {
  FastingCalendarContext,
  getCheckoutOptions,
  IntakeAnswers,
  Language,
  NutritionProfile,
  previewCheckout,
  PriceOption,
  startPayment,
} from './api'
import {
  closeTelegramApp,
  hapticError,
  hapticLight,
  hapticMedium,
  hapticSelect,
  hapticSuccess,
  openCoachTelegramBot,
  syncTelegramBackButton,
} from './telegram'
import TopProgressBar from './TopProgressBar'
import BankAccountCard from './BankAccountCard'
import { trackMovement } from './telemetry'

type Props = {
  initData: string
  language: Language
  firstName: string
  answers: IntakeAnswers
  profile: Partial<NutritionProfile>
  intakeState: string
}

type Step = 'PROFILE' | 'MEALS' | 'START' | 'DURATION' | 'SERVICE'

type Config = {
  meals_per_day: 3 | 4 | 5
  start_date: string
  duration_days: 7 | 14 | 30
  service_type: 'PLAN' | 'FOLLOW_UP'
}

const text = {
  AM: {
    profileEyebrow: 'የእርስዎ የአመጋገብ መገለጫ',
    profileTitle: (name: string) => `${name}፣ የNutrition Profileዎ ዝግጁ ነው`,
    profileBody: 'እነዚህ ቁጥሮች በዕድሜዎ፣ ቁመትዎ፣ ክብደትዎ፣ የቀን እንቅስቃሴዎ እና በመረጡት ግብ መሠረት ተሰልተዋል። ይህ የምግብ ፕላንዎን ለመገንባት የምንጠቀምበት መነሻ ነው።',
    kcalExplain: 'kcal በቀን ሰውነትዎ ለግብዎ የሚፈልገውን የምግብ ኃይል ይወክላል። ቁጥሩ የመጨረሻ የህክምና ውጤት ሳይሆን ለፕላን የሚያገለግል የተዋቀረ መነሻ ነው።',
    continue: 'ቀጥል',
    mealsTitle: 'በቀን ስንት ጊዜ መመገብ ለእርስዎ ይመቻል?',
    mealsBody: 'የምግብ ብዛቱ የቀኑን ካሎሪ እና ፕሮቲን በምግቦቹ መካከል እንዴት እንደምንከፋፍል ይቀይራል። በተግባር ሊከተሉት የሚችሉትን ይምረጡ።',
    startTitle: 'ፕላንዎን መቼ መጀመር ይፈልጋሉ?',
    startBody: 'እያንዳንዱ ፕላን ከመላኩ በፊት ይገመገማል። ስለዚህ የመጀመሪያው ቀን ከነገ ጀምሮ ሊሆን ይችላል።',
    tomorrow: 'ነገ', nextMonday: 'ቀጣይ ሰኞ', chooseDate: 'ሌላ ቀን ይምረጡ',
    durationTitle: 'ፕላኑን ለስንት ቀን ይፈልጋሉ?',
    durationBody: 'ሁሉም አማራጮች በእርስዎ መረጃ ላይ የተመሰረቱ ናቸው። 14 እና 30 ቀን እቅዶች የ7 ቀን ዋና መዋቅሩን ከተዘጋጁ የምግብ ለውጦች (swaps) እና የወቅታዊ ጾም ድጋፍ ጋር በተዋቀረ መንገድ ያዞራሉ።',
    d7: '7 ቀን', d7Sub: 'የ1 ሳምንት ዋና መዋቅር',
    d14: '14 ቀን', d14Sub: 'የ2 ሳምንት ተዘዋዋሪ + Swaps',
    d30: '30 ቀን', d30Sub: 'የ4 ሳምንት ሙሉ ስርዓት + ጾም',
    serviceTitle: 'የ30 ቀን ፕላንዎን እንዴት ይፈልጋሉ?',
    serviceBody: 'መደበኛው ፕላን አንድ የተገመገመ የ30 ቀን ስርዓት ይሰጣል። Follow-Up ደግሞ በየሳምንቱ አጭር check-in እና አስፈላጊ ሲሆን ማስተካከያ ያካትታል።',
    planOnly: 'Meal Plan', followUp: 'Meal Plan + Follow-Up',
    summaryTitle: 'የፕላንዎ ማጠቃለያ',
    summaryBody: 'ክፍያ ከመጀመሩ በፊት የመረጡትን ነገር አንድ ጊዜ ያረጋግጡ።',
    prepareCheckout: 'ወደ ክፍያ ዝግጅት ቀጥል',
    pricingMissing: 'የዚህ አማራጭ ዋጋ በdemo database ውስጥ ገና አልተዘጋጀም። ይህ የpricing configuration ችግኝ ነው፤ የእርስዎ መረጃ አልጠፋም።',
    manualPricing: 'አገርዎ “Other” ስለሆነ ዋጋው በእጅ ይረጋገጣል። ምንም ክፍያ አሁን አይወሰድም።',
    checkoutReady: 'የክፍያ ዝግጅት ደረጃ ዝግጁ ነው',
    checkoutDemo: 'Phase 4 እዚህ ይቆማል። Phase 5 የCBE / Abyssinia የክፍያ እና verification flowን ያገናኛል።',
    loadingPrice: 'የዋጋ ማስተካከያን በመፈተሽ ላይ…',
    back: 'ተመለስ',
  },
  EN: {
    profileEyebrow: 'YOUR NUTRITION PROFILE',
    profileTitle: (name: string) => `${name}, your nutrition profile is ready`,
    profileBody: 'These targets were calculated from your age, height, weight, activity and selected goal. They are the structured starting point used to build your personalized meal plan.',
    kcalExplain: 'Daily kcal represents the food energy target used to structure your plan. It is a planning estimate, not a medical diagnosis or guarantee.',
    continue: 'Continue',
    mealsTitle: 'How many meals fit your day?',
    mealsBody: 'Meal frequency changes how your daily energy and protein are distributed. Choose the structure you can realistically follow.',
    startTitle: 'When would you like to start?',
    startBody: 'Every plan is reviewed before release, so the earliest selectable start is tomorrow.',
    tomorrow: 'Tomorrow', nextMonday: 'Next Monday', chooseDate: 'Choose another date',
    durationTitle: 'How long should we prepare your plan for?',
    durationBody: 'Every option is fully personalized. The 14- and 30-day systems use a structured rotation with smart swaps and seasonal fasting support rather than unguided guesswork.',
    d7: '7 days', d7Sub: '1-Week Foundation',
    d14: '14 days', d14Sub: '2-Week Rotation + Swaps',
    d30: '30 days', d30Sub: '4-Week System + Fasting Support',
    serviceTitle: 'How would you like your 30-day plan?',
    serviceBody: 'The standard plan gives you one reviewed 30-day system. Follow-Up adds short weekly check-ins and adjustments when needed.',
    planOnly: 'Meal Plan', followUp: 'Meal Plan + Follow-Up',
    summaryTitle: 'Your plan summary',
    summaryBody: 'Confirm the structure you selected before we prepare checkout.',
    prepareCheckout: 'Prepare checkout',
    pricingMissing: 'Pricing for this option has not been configured in the demo database yet. Your assessment is saved; this is a pricing configuration issue only.',
    manualPricing: 'Because your country is under Other, the price requires manual confirmation. No payment is collected yet.',
    checkoutReady: 'Checkout preparation is ready',
    checkoutDemo: 'Phase 4 stops here. Phase 5 connects the CBE / Abyssinia payment and verification flow.',
    loadingPrice: 'Checking pricing configuration…',
    back: 'Back',
  },
} as const

function tomorrowISO() {
  const d = new Date()
  d.setDate(d.getDate() + 1)
  return localISO(d)
}

function nextMondayISO() {
  const d = new Date()
  const day = d.getDay()
  let delta = (8 - day) % 7
  if (delta === 0) delta = 7
  d.setDate(d.getDate() + delta)
  if (localISO(d) < tomorrowISO()) d.setDate(d.getDate() + 7)
  return localISO(d)
}

function localISO(d: Date) {
  const y = d.getFullYear()
  const m = `${d.getMonth() + 1}`.padStart(2, '0')
  const day = `${d.getDate()}`.padStart(2, '0')
  return `${y}-${m}-${day}`
}

function dateFromISO(value: string): Date {
  const [year, month, day] = value.split('-').map(Number)
  return new Date(year, month - 1, day, 12)
}

function formatGregorian(value: string, language: Language): string {
  return new Intl.DateTimeFormat(language === 'AM' ? 'am-ET' : 'en-US', {
    year: 'numeric', month: 'long', day: 'numeric',
  }).format(dateFromISO(value))
}

function formatEthiopian(value: string, language: Language): string {
  return new Intl.DateTimeFormat(language === 'AM' ? 'am-ET-u-ca-ethiopic' : 'en-US-u-ca-ethiopic', {
    year: 'numeric', month: 'long', day: 'numeric', calendar: 'ethiopic',
  }).format(dateFromISO(value))
}

function DualDate({ value, language }: { value: string; language: Language }) {
  return <span className="dual-date"><strong>{formatEthiopian(value, language)}</strong><small>{formatGregorian(value, language)}</small></span>
}

function CalendarPicker({ value, min, language, onChange }: { value: string; min: string; language: Language; onChange: (value: string) => void }) {
  const [calendar, setCalendar] = useState<'ETHIOPIAN' | 'GREGORIAN'>(language === 'AM' ? 'ETHIOPIAN' : 'GREGORIAN')
  const selected = dateFromISO(value)
  const minimum = dateFromISO(min)
  const common = {
    mode: 'single' as const,
    selected,
    defaultMonth: selected,
    disabled: { before: minimum },
    onSelect: (date: Date | undefined) => { if (date) onChange(localISO(date)) },
  }
  return <div className="calendar-picker-shell">
    <div className="calendar-toggle" role="group" aria-label="Calendar system">
      <button type="button" className={calendar === 'ETHIOPIAN' ? 'selected' : ''} onClick={() => setCalendar('ETHIOPIAN')}>የኢትዮጵያ</button>
      <button type="button" className={calendar === 'GREGORIAN' ? 'selected' : ''} onClick={() => setCalendar('GREGORIAN')}>Gregorian</button>
    </div>
    {calendar === 'ETHIOPIAN'
      ? <EthiopicDayPicker {...common} numerals="latn" />
      : <GregorianDayPicker {...common} />}
    <div className="calendar-selection"><small>{language === 'AM' ? 'የተመረጠው ቀን' : 'SELECTED DATE'}</small><DualDate value={value} language={language} /></div>
  </div>
}

function FastingCalendarPanel({ context, language }: { context: FastingCalendarContext | undefined; language: Language }) {
  if (!context?.seasonal_selected || context.overlaps.length === 0) return null
  return <div className="fasting-overlap-panel">
    <div className="fasting-overlap-heading"><span>✦</span><div><small>{language === 'AM' ? 'የጾም ቀናት' : 'FASTING CALENDAR'}</small><strong>{language === 'AM' ? 'ከፕላንዎ ጋር የሚገናኝ' : 'Overlapping your plan'}</strong></div></div>
    {context.overlaps.map((season) => <div className="fasting-season-card" key={season.rule_id}>
      <strong>{season.name}</strong>
      <DualDate value={season.overlap_start} language={language} />
      {season.overlap_end !== season.overlap_start && <><span className="date-separator">→</span><DualDate value={season.overlap_end} language={language} /></>}
      <em>{season.overlap_days} {language === 'AM' ? 'የጾም ቀናት በፕላኑ ውስጥ' : `fasting day${season.overlap_days === 1 ? '' : 's'} in this plan`}</em>
    </div>)}
  </div>
}

function formatAmount(amount: number, currency: string) {
  return currency === 'ETB' ? `${amount.toLocaleString()} Br` : `$${amount.toLocaleString()}`
}

function formatPrice(price: PriceOption | undefined) {
  if (!price) return '—'
  return formatAmount(Number(price.amount), price.currency)
}

function originalAnchorPrice(price: PriceOption | undefined) {
  if (!price) return null
  const orig = Number(price.original_amount)
  const curr = Number(price.amount)
  if (Number.isFinite(orig) && orig > curr) {
    return formatAmount(orig, price.currency)
  }
  return null
}

function getSavingsPill(
  price: { currency?: string | null; amount?: string | null; original_amount?: string | null; discount_pct?: number } | null | undefined,
  language: Language,
) {
  if (!price?.currency || !price?.amount) return null
  const current = Number(price.amount)
  const original = Number(price.original_amount)
  if (!Number.isFinite(original) || original <= current) return null
  const saved = Math.round((original - current) * 100) / 100
  const pct = price.discount_pct && price.discount_pct > 0
    ? price.discount_pct
    : Math.round(((original - current) / original) * 100)
  const savedText = formatAmount(saved, price.currency)
  return language === 'AM' ? `${savedText} ቅናሽ (${pct}%)` : `Save ${savedText} (${pct}% OFF)`
}

const WAIVER_VERSION = 'V1_2026_12'

const WAIVER_COPY = {
  AM: {
    title: 'የምግብ ፕላን ስምምነት እና ማረጋገጫ',
    subtitle: 'Waiver & Acknowledgment',
    body: 'ይህ በኮች ህላዌ የሚዘጋጀው የምግብ ፕላን ለአጠቃላይ የአካል ብቃት እና የትምህርት ግንዛቤ ብቻ የተዘጋጀ እንጂ የህክምና ወይም የRegistered Dietitian የክሊኒካል ምክር አለመሆኑን፣ እንዲሁም የተለየ ውጤት ዋስትና እንደማይሰጥ ተረድቻለሁ። በአመጋገብ ላይ ለውጥ ከማድረጌ በፊት ብቁ የጤና ባለሙያ እንዳማከርኩ ወይም እንደማማክር፣ ማንኛውንም የምግብ አለርጂ ወይም አለመስማማት (intolerance) የማሳወቅ፣ የምግብ ይዘት መግለጫዎችን (labels) የማረጋገጥ እና ደህንነቱ የተጠበቀ የምግብ አዘገጃጀት የመከተል ሙሉ ኃላፊነት የእኔ ብቻ መሆኑን አረጋግጣለሁ። ይህንን ፕላን በራሴ ፈቃድና ኃላፊነት የምከተል ሲሆን፣ ከአጠቃቀሙ ጋር በተያያዘ ለሚከሰት ማንኛውም ጉዳት፣ የይገባኛል ጥያቄ ወይም አሉታዊ ምላሽ ኮች ህላዌን ከተጠያቂነት ነጻ አደርጋለሁ።',
    checkbox: 'የምግብ ፕላን ስምምነት እና ማረጋገጫውን አንብቤ ተስማምቻለሁ',
    hint: 'ወደ ክፍያ ከመቀጠልዎ በፊት ከላይ ያለውን የስምምነት ሳጥን ይምረጡ።',
  },
  EN: {
    title: 'Meal Plan Waiver & Acknowledgment',
    subtitle: 'Required before payment',
    body: 'I understand that the meal plan provided by Coach Hilawe is for general fitness and educational purposes only, does not constitute medical or Registered Dietitian advice, and does not guarantee specific results. I confirm that I have consulted or will consult a qualified healthcare provider before making dietary changes, and that I am solely responsible for disclosing all allergies or intolerances, checking ingredient labels, and following safe food preparation practices. I voluntarily follow this plan at my own risk and release and hold harmless Coach Hilawe from any liability, claims, or adverse reactions arising from its use.',
    checkbox: 'I have read and agree to the Meal Plan Waiver & Acknowledgment',
    hint: 'Tick the agreement checkbox above to unlock payment.',
  },
} as const

function CoachGuaranteeCard({ language }: { language: Language }) {
  return (
    <div className="coach-guarantee-card">
      <div className="guarantee-badge">
        <span className="shield-icon">🛡️</span>
        <strong>{language === 'AM' ? '100% የእርካታ ዋስትና' : '100% Satisfaction Guarantee'}</strong>
      </div>
      <p className="guarantee-text">
        {language === 'AM'
          ? 'እያንዳንዱ የምግብ ፕላን ለሰውነትዎና ለግብዎ በሚስማማ መልኩ በCoach Hilawe እና በስነ-ምግብ ቡድናችን በጥንቃቄ ተገምግሞና ተስተካክሎ ነው የሚደርስዎት።'
          : 'Every meal plan is individually calibrated and manually verified by Coach Hilawe and our clinical nutrition team before release.'}
      </p>
      <span className="verified-pill">
        <span className="check-dot">✓</span> {language === 'AM' ? 'በCoach Hilawe የተረጋገጠ' : 'Verified by Coach Hilawe'}
      </span>
    </div>
  )
}

export default function ProfileCheckoutFlow({ initData, language, firstName, answers, profile, intakeState }: Props) {
  const t = text[language]
  const saved = (answers.plan_configuration || {}) as Partial<Config>
  const [step, setStep] = useState<Step>(
    intakeState === 'CHECKOUT_READY' && saved.duration_days
      ? (saved.duration_days === 30 ? 'SERVICE' : 'DURATION')
      : 'PROFILE'
  )
  const [config, setConfig] = useState<Config>({
    meals_per_day: saved.meals_per_day || 4,
    start_date: saved.start_date || tomorrowISO(),
    duration_days: saved.duration_days || 30,
    service_type: saved.service_type || 'PLAN',
  })
  const [prices, setPrices] = useState<PriceOption[]>([])
  const [pricingMode, setPricingMode] = useState<'AUTOMATIC' | 'MANUAL'>('AUTOMATIC')
  const [loading, setLoading] = useState(false)
  const submitLockRef = useRef(false)
  const [result, setResult] = useState<Awaited<ReturnType<typeof previewCheckout>> | null>(null)
  const [waiverAccepted, setWaiverAccepted] = useState(false)
  const [paymentResult, setPaymentResult] = useState<Awaited<ReturnType<typeof startPayment>> | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    void getCheckoutOptions(initData)
      .then((response) => { setPrices(response.prices); setPricingMode(response.pricing_mode) })
      .catch((cause) => setError(cause instanceof Error ? cause.message : 'Unable to load pricing'))
  }, [initData])

  const selectedPrice = useMemo(
    () => prices.find((item) => item.duration_days === config.duration_days && item.service_type === config.service_type),
    [prices, config.duration_days, config.service_type],
  )

  const [direction, setDirection] = useState<'forward' | 'backward'>('forward')

  function go(next: Step) {
    hapticMedium()
    setError('')
    setDirection('forward')
    setStep(next)
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  function goBack() {
    if (result) {
      hapticSelect()
      setResult(null)
      return
    }
    const prevMap: Partial<Record<Step, Step>> = {
      MEALS: 'PROFILE',
      START: 'MEALS',
      DURATION: 'START',
      SERVICE: 'DURATION',
    }
    const prev = prevMap[step]
    if (prev) {
      hapticSelect()
      setError('')
      setDirection('backward')
      setStep(prev)
      window.scrollTo({ top: 0, behavior: 'smooth' })
    }
  }

  useEffect(() => {
    const isNested = Boolean(result) || (step !== 'PROFILE' && !paymentResult)
    const cleanup = syncTelegramBackButton(isNested, goBack)
    return cleanup
  }, [step, result, paymentResult, config.duration_days])

  useEffect(() => {
    trackMovement(step === 'PROFILE' ? 'PROFILE' : 'CHECKOUT', step, {
      duration_days: config.duration_days,
      service_type: config.service_type,
      meals_per_day: config.meals_per_day,
      target_kcal: profile?.target_kcal,
    })
  }, [step, config.duration_days, config.service_type])

  async function submit() {
    if (loading || submitLockRef.current) return
    submitLockRef.current = true
    setLoading(true)
    setError('')
    hapticMedium()
    try {
      const response = await previewCheckout(initData, config)
      setResult(response)
      hapticSuccess()
    } catch (cause) {
      hapticError()
      setError(cause instanceof Error ? cause.message : 'Unable to prepare checkout')
    } finally {
      setLoading(false)
      submitLockRef.current = false
    }
  }

  async function beginPayment() {
    if (loading || submitLockRef.current) return
    if (!waiverAccepted) {
      hapticError()
      setError(WAIVER_COPY[language].hint)
      return
    }
    submitLockRef.current = true
    setLoading(true)
    setError('')
    hapticMedium()
    try {
      const response = await startPayment(initData, {
        ...config,
        waiver_accepted: true,
        waiver_version: WAIVER_VERSION,
      })
      trackMovement('PAYMENT', 'PAYMENT_STARTED', {
        duration_days: config.duration_days,
        service_type: config.service_type,
      }, true)
      setPaymentResult(response)
      window.scrollTo({ top: 0, behavior: 'instant' })
      hapticSuccess()
    } catch (cause) {
      hapticError()
      setError(cause instanceof Error ? cause.message : 'Unable to start payment')
    } finally {
      setLoading(false)
      submitLockRef.current = false
    }
  }

  if (paymentResult) {
    const payment = paymentResult.payment
    const settlement = payment?.settlement_amount && payment?.settlement_currency
      ? (payment.settlement_currency === 'ETB' ? `${Number(payment.settlement_amount).toLocaleString()} Br` : `$${Number(payment.settlement_amount).toLocaleString()}`)
      : '—'

    return (
      <section className="phase5-payment-stage">
        <TopProgressBar active={loading} />

        {/* 1. Status Header */}
        <div className="payment-hero-header">
          <div className="payment-status-pill">
            <span className="pulse-dot green" />
            <span>{language === 'AM' ? 'ክፍያ ይጠበቃል · ቦታዎ ተይዟል' : 'ORDER CONFIRMED · RESERVED'}</span>
          </div>
          <h1 className="payment-headline">
            {language === 'AM' ? 'የባንክ ክፍያዎን ያጠናቅቁ' : 'Complete Your Bank Transfer'}
          </h1>
          <p className="payment-sublead">
            {language === 'AM'
              ? 'ከታች ወደ አንዱ የባንክ አካውንት የተጠቀሰውን መጠን ያስተላልፉ። ከዚያ Screenshot ወደ @CoachHilaweBot ይላኩ።'
              : 'Transfer the exact amount below to either CBE or BOA. Then send the receipt screenshot to @CoachHilaweBot.'}
          </p>
        </div>

        {/* 2. Minimalist Luxury Amount Card */}
        <div className="luxury-amount-card">
          <div className="amount-card-inner">
            <span className="amount-label">
              {language === 'AM' ? 'የሚተላለፈው ትክክለኛ መጠን' : 'EXACT AMOUNT TO TRANSFER'}
            </span>
            <div className="amount-display-row">
              <strong className="amount-value">{settlement}</strong>
              <span className="currency-badge">ETB</span>
            </div>
            <div className="amount-trust-footer">
              <span className="trust-shield">🛡️</span>
              <span>{language === 'AM' ? 'ያለ ምንም ተጨማሪ ክፍያ · ልዩ የPilot ዋጋ' : 'Locked Pilot Price · Zero Extra Fees'}</span>
            </div>
          </div>
        </div>

        {/* 3. REPEATED CALLOUT #1: High Visibility Telegram Screenshot Alert */}
        <div className="tg-screenshot-alert-card">
          <div className="tg-alert-icon-box">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="currentColor">
              <path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm4.64 6.8c-.15 1.58-.8 5.42-1.13 7.19-.14.75-.42 1-.68 1.03-.58.05-1.02-.38-1.58-.75-.88-.58-1.38-.94-2.23-1.5-.99-.65-.35-1.01.22-1.59.15-.15 2.71-2.48 2.76-2.69a.2.2 0 00-.05-.18c-.06-.05-.14-.03-.21-.02-.09.02-1.49.95-4.22 2.79-.4.27-.76.41-1.08.4-.36-.01-1.04-.2-1.55-.37-.63-.2-1.12-.31-1.08-.66.02-.18.27-.36.75-.55 2.92-1.27 4.86-2.11 5.83-2.52 2.78-1.16 3.35-1.36 3.73-1.36.08 0 .27.02.39.12.1.08.13.19.14.27-.01.06.01.24 0 .39z"/>
            </svg>
          </div>
          <div className="tg-alert-content">
            <strong className="tg-alert-title">
              {language === 'AM'
                ? 'ክፍያውን እንደፈጸሙ Screenshot ይላኩ!'
                : 'Send Screenshot to @CoachHilaweBot'}
            </strong>
            <p className="tg-alert-text">
              {language === 'AM'
                ? 'ክፍያውን እንደፈጸሙ የደረሰኙን Screenshot በማንሳት ወደ Telegram Bot (@CoachHilaweBot) መላክዎን አይርሱ!'
                : 'As soon as you complete the transfer, take a clear screenshot of your receipt and send it to @CoachHilaweBot on Telegram.'}
            </p>
          </div>
        </div>

        {/* 4. Bank Account Cards */}
        <div className="bank-card-section-label">
          <span>{language === 'AM' ? 'የባንክ አካውንቶች (ለመቅዳት ይጫኑ)' : 'BANK ACCOUNTS (TAP TO COPY)'}</span>
        </div>
        <div className="bank-stack">
          {paymentResult.payment_accounts.map((bank) => (
            <BankAccountCard key={bank.code} bank={bank} language={language} />
          ))}
        </div>

        {/* 5. REPEATED CALLOUT #2: Step-by-Step Telegram Verification Protocol */}
        <div className="verification-steps-card">
          <div className="steps-header">
            <span className="steps-eyebrow">VERIFICATION PROTOCOL</span>
            <strong className="steps-title">
              {language === 'AM' ? 'የክፍያ ማረጋገጫ 3 ቀላል ደረጃዎች' : '3 Easy Steps to Activate'}
            </strong>
          </div>
          <ol className="verification-step-list">
            <li className="step-item">
              <span className="step-num">1</span>
              <div>
                <strong>{language === 'AM' ? 'ገንዘቡን ያስተላልፉ' : 'Transfer the Amount'}</strong>
                <p>{language === 'AM' ? 'ከላይ ከተዘረዘሩት CBE ወይም Abyssinia አካውንቶች ወደ አንዱ ያስተላልፉ።' : 'Send exact amount using mobile banking or ATM to CBE or BOA.'}</p>
              </div>
            </li>
            <li className="step-item">
              <span className="step-num">2</span>
              <div>
                <strong>{language === 'AM' ? 'Screenshot ያንሱ' : 'Capture Receipt Screenshot'}</strong>
                <p>{language === 'AM' ? 'የተሳካውን ክፍያ የሚያሳይ የሞባይል ባንኪንግ ደረሰኝ ወይም የSMS ማረጋገጫ screenshot ያንሱ።' : 'Take a clear screenshot of the successful transfer receipt or SMS confirmation.'}</p>
              </div>
            </li>
            <li className="step-item highlight-step">
              <span className="step-num highlight">3</span>
              <div>
                <strong className="tg-highlight-text">
                  {language === 'AM' ? 'ደረሰኙን ወደ @CoachHilaweBot ይላኩ' : 'Send Screenshot to @CoachHilaweBot'}
                </strong>
                <p>
                  {language === 'AM'
                    ? 'ወደ Telegram Bot (@CoachHilaweBot) ተመልሰው ደረሰኙን ይላኩ። በደቂቃዎች ውስጥ ተረጋግጦ ፕላንዎ ይደርስዎታል።'
                    : 'Return to Telegram and send your receipt screenshot directly to @CoachHilaweBot. Verification is completed within minutes.'}
                </p>
              </div>
            </li>
          </ol>
        </div>

        {/* 6. Action CTAs */}
        <div className="payment-actions-group">
          <button
            type="button"
            className="tg-primary-button"
            onClick={() => openCoachTelegramBot()}
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor">
              <path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm4.64 6.8c-.15 1.58-.8 5.42-1.13 7.19-.14.75-.42 1-.68 1.03-.58.05-1.02-.38-1.58-.75-.88-.58-1.38-.94-2.23-1.5-.99-.65-.35-1.01.22-1.59.15-.15 2.71-2.48 2.76-2.69a.2.2 0 00-.05-.18c-.06-.05-.14-.03-.21-.02-.09.02-1.49.95-4.22 2.79-.4.27-.76.41-1.08.4-.36-.01-1.04-.2-1.55-.37-.63-.2-1.12-.31-1.08-.66.02-.18.27-.36.75-.55 2.92-1.27 4.86-2.11 5.83-2.52 2.78-1.16 3.35-1.36 3.73-1.36.08 0 .27.02.39.12.1.08.13.19.14.27-.01.06.01.24 0 .39z"/>
            </svg>
            <span>
              {language === 'AM'
                ? 'ደረሰኝ ለመላክ ወደ @CoachHilaweBot ይሂዱ'
                : 'Open @CoachHilaweBot to Send Screenshot'}
            </span>
          </button>

          <button
            type="button"
            className="secondary-close-button"
            onClick={() => closeTelegramApp()}
          >
            {language === 'AM'
              ? 'ክፍያ ፈጽሜያለሁ · Mini Appን ዝጋ'
              : 'I Have Paid · Close Mini App'}
          </button>
        </div>

        {/* 7. Bottom Assurance */}
        <p className="payment-security-note">
          🔒 {language === 'AM'
            ? 'አካውንትዎ በCoach Hilawe Bot (@CoachHilaweBot) ደህንነቱ በተጠበቀ ሁኔታ የተገናኘ ነው። ደረሰኙ ሲደርሰን ማረጋገጫ በBot ይላክልዎታል።'
            : 'Your order is securely linked to Coach Hilawe Bot (@CoachHilaweBot). Confirmation will be sent immediately upon receipt verification.'}
        </p>
      </section>
    )
  }

  if (result) {
    return <section className="phase4-stage checkout-result">
      <TopProgressBar active={loading} />
      <div className="checkout-scarcity-strip" style={{ marginBottom: 16 }}>
        <span className="flame-icon">🔥</span>
        <span>
          {language === 'AM'
            ? 'የመጀመሪያው ዙር (Pilot)፦ 5 ቦታዎች ብቻ። ልዩ የቅናሽ ዋጋ በሰዓት ቆጣሪው ያበቃል።'
            : 'Round 1 Pilot: Capped at 5 clients only. Special launch price ends with timer.'}
        </span>
      </div>
      <div className={`completion-mark ${result.pricing_status === 'READY' ? '' : 'soft'}`}>{result.pricing_status === 'READY' ? '✓' : '…'}</div>
      <p className="eyebrow">CHECKOUT · {result.pricing_status.replace(/_/g, ' ')}</p>
      <h1>{result.pricing_status === 'READY' ? t.checkoutReady : result.pricing_status === 'MANUAL_REVIEW_REQUIRED' ? t.manualPricing : t.pricingMissing}</h1>
      {result.price?.amount && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 10, flexWrap: 'wrap', margin: '14px 0' }}>
          <div className="hero-price" style={{ margin: 0 }}>
            {result.price.currency === 'ETB' ? `${Number(result.price.amount).toLocaleString()} Br` : `$${Number(result.price.amount).toLocaleString()}`}
          </div>
          {getSavingsPill(result.price, language) && (
            <span className="savings-pill">{getSavingsPill(result.price, language)}</span>
          )}
        </div>
      )}
      <div className="summary-grid compact-summary">
        <Summary label={language === 'AM' ? 'ቀናት' : 'Duration'} value={`${config.duration_days}`} />
        <Summary label={language === 'AM' ? 'ምግብ / ቀን' : 'Meals / day'} value={`${config.meals_per_day}`} />
        <Summary label={language === 'AM' ? 'መጀመሪያ' : 'Starts'} value={`${formatEthiopian(result.configuration.start_date, language)} / ${formatGregorian(result.configuration.start_date, language)}`} />
        <Summary label={language === 'AM' ? 'አገልግሎት' : 'Service'} value={config.service_type === 'FOLLOW_UP' ? 'Follow-Up' : 'Meal Plan'} />
      </div>
      <FastingCalendarPanel context={result.fasting_calendar} language={language} />
      <CoachGuaranteeCard language={language} />
      {result.pricing_status === 'READY' && (
        <div className={`waiver-card ${waiverAccepted ? 'accepted' : ''}`}>
          <div className="waiver-header">
            <span className="waiver-icon">⚖️</span>
            <div className="waiver-titles">
              <strong>{WAIVER_COPY[language].title}</strong>
              <small>{WAIVER_COPY[language].subtitle}</small>
            </div>
          </div>
          <div className="waiver-body">{WAIVER_COPY[language].body}</div>
          <label
            className={`waiver-agree-row ${waiverAccepted ? 'checked' : ''}`}
            onClick={() => hapticSelect()}
          >
            <input
              type="checkbox"
              checked={waiverAccepted}
              onChange={(e) => {
                setWaiverAccepted(e.target.checked)
                if (e.target.checked) setError('')
              }}
            />
            <span className="waiver-box" aria-hidden="true">
              {waiverAccepted ? '✓' : ''}
            </span>
            <span className="waiver-agree-label">{WAIVER_COPY[language].checkbox}</span>
          </label>
        </div>
      )}
      <p className="lead checkout-note">{result.pricing_status === 'READY' ? (language === 'AM' ? 'ዋጋዎ ተረጋግጧል። ቀጥለው የCBE / Abyssinia የክፍያ መመሪያዎን ይክፈቱ።' : 'Your price is confirmed. Continue to open the CBE / Abyssinia payment instructions.') : result.pricing_status === 'MANUAL_REVIEW_REQUIRED' ? t.manualPricing : t.pricingMissing}</p>
      {result.pricing_status === 'READY' && !waiverAccepted && (
        <p className="waiver-hint">{WAIVER_COPY[language].hint}</p>
      )}
      {result.pricing_status === 'READY' && (
        <button
          className={`primary-button tall ${loading ? 'is-loading' : ''}`}
          disabled={loading || !waiverAccepted}
          onClick={() => void beginPayment()}
        >
          {loading ? (
            <>
              <span className="button-spinner inverted" />
              <span>{language === 'AM' ? 'በማዘጋጀት ላይ…' : 'Preparing…'}</span>
            </>
          ) : (
            (language === 'AM' ? 'ወደ ክፍያ ቀጥል →' : 'Continue to payment →')
          )}
        </button>
      )}
      <button className="secondary-button wide" onClick={() => setResult(null)}>← {t.back}</button>
    </section>
  }

  return <section className="phase4-stage">
    <TopProgressBar active={loading} />
    <div className="phase4-progress"><span className={step === 'PROFILE' ? 'active' : 'done'}>01</span><i /><span className={['MEALS','START'].includes(step) ? 'active' : ['DURATION','SERVICE'].includes(step) ? 'done' : ''}>02</span><i /><span className={['DURATION','SERVICE'].includes(step) ? 'active' : ''}>03</span></div>

    <div key={step} className={`step-animated-shell ${direction}`}>
      {step === 'PROFILE' && <>
      <p className="eyebrow">{t.profileEyebrow}</p>
      <h1>{t.profileTitle(firstName)}</h1>
      <p className="lead">{t.profileBody}</p>
      <div className="nutrition-hero"><small>DAILY ENERGY</small><strong>{profile.target_kcal ?? '—'}</strong><span>kcal / day</span></div>
      <div className="macro-grid">
        <Metric label="PROTEIN" value={`${profile.protein_g ?? '—'} g`} />
        <Metric label="CARBS" value={`${profile.carbs_g ?? '—'} g`} />
        <Metric label="FAT" value={`${profile.fat_g ?? '—'} g`} />
      </div>
      <p className="explain-box">{t.kcalExplain}</p>
      <details className="technical-details"><summary>{language === 'AM' ? 'Technical details ይመልከቱ' : 'View technical details'}</summary><div><span>BMR <b>{profile.bmr_kcal ?? '—'} kcal</b></span><span>TDEE <b>{profile.tdee_kcal ?? '—'} kcal</b></span><span>Activity factor <b>{profile.activity_factor ?? '—'}</b></span><span>Source <b>Hilawe Meal OS v1.3</b></span></div></details>
      <button className="primary-button tall" onClick={() => go('MEALS')}>{t.continue} →</button>
    </>}

    {step === 'MEALS' && <>
      <h1>{t.mealsTitle}</h1><p className="lead">{t.mealsBody}</p>
      <div className="meal-count-grid">{([3,4,5] as const).map((count) => <button key={count} className={config.meals_per_day === count ? 'selected' : ''} onClick={() => setConfig({ ...config, meals_per_day: count })}><strong>{count}</strong><span>{language === 'AM' ? 'ምግቦች / ቀን' : 'meals / day'}</span><small>{count === 3 ? (language === 'AM' ? 'ትልቅ ምግብ፣ ጥቂት ጊዜ' : 'Larger meals, fewer eating times') : count === 4 ? (language === 'AM' ? '3 ዋና ምግቦች + 1 snack' : '3 main meals + 1 snack') : (language === 'AM' ? 'ትንሽ ትንሽ በብዙ ጊዜ' : 'Smaller meals spread through the day')}</small></button>)}</div>
      <FlowButtons back={() => go('PROFILE')} next={() => go('START')} backText={t.back} nextText={t.continue} />
    </>}

    {step === 'START' && <>
      <h1>{t.startTitle}</h1><p className="lead">{t.startBody}</p>
      <div className="start-date-grid">
        <button className={config.start_date === tomorrowISO() ? 'selected' : ''} onClick={() => setConfig({ ...config, start_date: tomorrowISO() })}><strong>{t.tomorrow}</strong><DualDate value={tomorrowISO()} language={language} /></button>
        <button className={config.start_date === nextMondayISO() ? 'selected' : ''} onClick={() => setConfig({ ...config, start_date: nextMondayISO() })}><strong>{t.nextMonday}</strong><DualDate value={nextMondayISO()} language={language} /></button>
      </div>
      <p className="calendar-label">{t.chooseDate}</p>
      <CalendarPicker value={config.start_date} min={tomorrowISO()} language={language} onChange={(start_date) => setConfig({ ...config, start_date })} />
      <FlowButtons back={() => go('MEALS')} next={() => go('DURATION')} backText={t.back} nextText={t.continue} />
    </>}

    {step === 'DURATION' && <>
      <div className="checkout-scarcity-strip">
        <span className="flame-icon">🔥</span>
        <span>
          {language === 'AM'
            ? 'የመጀመሪያው ዙር (Pilot)፦ 5 ቦታዎች ብቻ። ልዩ የቅናሽ ዋጋ በሰዓት ቆጣሪው ያበቃል።'
            : 'Round 1 Pilot: Capped at 5 clients only. Special launch price ends with timer.'}
        </span>
      </div>
      <h1>{t.durationTitle}</h1><p className="lead">{t.durationBody}</p>
      <div className="duration-grid">{([7,14,30] as const).map((days) => {
        const p = prices.find((item) => item.duration_days === days && item.service_type === 'PLAN')
        const orig = originalAnchorPrice(p)
        const isPopular = days === 30
        const pct = p?.discount_pct && p.discount_pct > 0
          ? p.discount_pct
          : (p?.original_amount && Number(p.original_amount) > Number(p.amount)
            ? Math.round(((Number(p.original_amount) - Number(p.amount)) / Number(p.original_amount)) * 100)
            : 27)
        const discountLabel = isPopular
          ? (language === 'AM' ? `🔥 ተመራጭ · ${pct}% ቅናሽ` : `🔥 MOST POPULAR · ${pct}% OFF`)
          : (language === 'AM' ? `${pct}% ቅናሽ` : `${pct}% OFF`)

        return (
          <button
            key={days}
            className={config.duration_days === days ? 'selected featured' : ''}
            onClick={() => setConfig({ ...config, duration_days: days, service_type: 'PLAN' })}
          >
            <div className="duration-card-header">
              <span>{days === 7 ? t.d7 : days === 14 ? t.d14 : t.d30}</span>
              <span className={`scarcity-pill ${isPopular ? 'popular' : ''}`}>{discountLabel}</span>
            </div>
            <div className="price-strike-wrap">
              {orig && pricingMode !== 'MANUAL' && <span className="price-original">{orig}</span>}
              <strong className="price-current">
                {pricingMode === 'MANUAL' ? (language === 'AM' ? 'ዋጋ ይረጋገጣል' : 'Manual quote') : formatPrice(p)}
              </strong>
            </div>
            <small>{days === 7 ? t.d7Sub : days === 14 ? t.d14Sub : t.d30Sub}</small>
          </button>
        )
      })}</div>
      <FlowButtons
        back={() => go('START')}
        next={() => (config.duration_days === 30 ? go('SERVICE') : void submit())}
        backText={t.back}
        nextText={config.duration_days === 30 ? t.continue : (language === 'AM' ? 'ወደ ክፍያ ቀጥል' : 'Continue to Checkout')}
        disabled={loading}
      />
    </>}

    {step === 'SERVICE' && <>
      <div className="checkout-scarcity-strip">
        <span className="flame-icon">⚡</span>
        <span>
          {language === 'AM'
            ? 'Follow-Up አገልግሎት ሳምንታዊ የ1-on-1 ክትትልና የፕላን ለውጥ ያካትታል።'
            : 'Follow-Up service adds dedicated weekly 1-on-1 check-ins and plan adjustments.'}
        </span>
      </div>
      <h1>{t.serviceTitle}</h1><p className="lead">{t.serviceBody}</p>
      <div className="service-grid">
        <button
          type="button"
          className={`service-option-card ${config.service_type === 'PLAN' ? 'selected' : ''}`}
          onClick={() => setConfig({ ...config, service_type: 'PLAN' })}
        >
          <span className="service-step-badge">01</span>
          <strong className="service-card-title">{t.planOnly}</strong>
          <div className="price-strike-wrap">
            {pricingMode !== 'MANUAL' && originalAnchorPrice(prices.find((item) => item.duration_days === 30 && item.service_type === 'PLAN')) && (
              <span className="price-original">
                {originalAnchorPrice(prices.find((item) => item.duration_days === 30 && item.service_type === 'PLAN'))}
              </span>
            )}
            <span className="price-current">
              {pricingMode === 'MANUAL'
                ? (language === 'AM' ? 'ዋጋ ይረጋገጣል' : 'Manual quote')
                : formatPrice(prices.find((item) => item.duration_days === 30 && item.service_type === 'PLAN'))}
            </span>
          </div>
        </button>

        <button
          type="button"
          className={`service-option-card ${config.service_type === 'FOLLOW_UP' ? 'selected premium' : ''}`}
          onClick={() => setConfig({ ...config, service_type: 'FOLLOW_UP' })}
        >
          <span className="service-step-badge plus">+</span>
          <div className="service-title-row">
            <strong className="service-card-title">{t.followUp}</strong>
            <span className="vip-badge">VIP COACHING</span>
          </div>
          <div className="price-strike-wrap">
            {pricingMode !== 'MANUAL' && originalAnchorPrice(prices.find((item) => item.duration_days === 30 && item.service_type === 'FOLLOW_UP')) && (
              <span className="price-original">
                {originalAnchorPrice(prices.find((item) => item.duration_days === 30 && item.service_type === 'FOLLOW_UP'))}
              </span>
            )}
            <span className="price-current">
              {pricingMode === 'MANUAL'
                ? (language === 'AM' ? 'ዋጋ ይረጋገጣል' : 'Manual quote')
                : formatPrice(prices.find((item) => item.duration_days === 30 && item.service_type === 'FOLLOW_UP'))}
            </span>
          </div>
          <em className="service-card-desc">
            {language === 'AM' ? 'ሳምንታዊ 1-on-1 check-in + አስፈላጊ ማስተካከያ (2 ቦታዎች ብቻ)' : 'Weekly 1-on-1 check-ins + adjustments (Strictly 2 spots)'}
          </em>
        </button>
      </div>
      <FlowButtons
        back={() => go('DURATION')}
        next={() => void submit()}
        backText={t.back}
        nextText={language === 'AM' ? 'ወደ ክፍያ ቀጥል' : 'Continue to Checkout'}
        disabled={loading}
      />
    </>}
    </div>
    {error && <div className="inline-error">{error}</div>}
  </section>
}

function Metric({ label, value }: { label: string; value: string }) { return <div className="metric-card"><small>{label}</small><strong>{value}</strong></div> }
function Summary({ label, value }: { label: string; value: string }) { return <div><small>{label}</small><strong>{value}</strong></div> }
function FlowButtons({
  back,
  next,
  backText,
  nextText,
  disabled = false,
}: {
  back: () => void
  next: () => void
  backText: string
  nextText: string
  disabled?: boolean
}) {
  const [navigating, setNavigating] = useState(false)
  const navLockRef = useRef(false)

  function handleBack() {
    if (disabled || navigating || navLockRef.current) return
    navLockRef.current = true
    setNavigating(true)
    hapticSelect()
    back()
    window.setTimeout(() => {
      navLockRef.current = false
      setNavigating(false)
    }, 200)
  }

  function handleNext() {
    if (disabled || navigating || navLockRef.current) return
    navLockRef.current = true
    setNavigating(true)
    hapticMedium()
    next()
    window.setTimeout(() => {
      navLockRef.current = false
      setNavigating(false)
    }, 200)
  }

  return (
    <div className={`flow-buttons ${navigating || disabled ? 'locked' : ''}`}>
      <button type="button" className="secondary-button" disabled={disabled || navigating} onClick={handleBack}>
        ← {backText}
      </button>
      <button type="button" className={`primary-button ${navigating ? 'is-loading' : ''}`} disabled={disabled || navigating} onClick={handleNext}>
        {navigating ? (
          <span className="button-spinner inverted" />
        ) : (
          <>
            <span>{nextText}</span> <span>→</span>
          </>
        )}
      </button>
    </div>
  )
}
