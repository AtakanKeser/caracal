import { useEffect, useRef, useState, type FormEvent } from 'react'
import * as api from '../api'
import { describeError } from '../api'
import { DECADES, MAX_SEED_TRACKS, MOODS } from '../lib/constants'
import { toggleValue } from '../lib/format'
import { toast } from '../lib/toast'
import type { Family, OnboardingRequest, Track } from '../types'
import { CaracalMark } from './CaracalMark'
import { Chip } from './Chip'
import { RefreshIcon, SendIcon } from './Icons'
import { SeedSearch } from './SeedSearch'
import '../onboarding.css'

interface OnboardingProps {
  submitting: boolean
  onSubmit: (data: OnboardingRequest) => void
}

interface FamiliesResult {
  attempt: number
  list: Family[] | null
}

const STEPS = [
  {
    name: 'Your taste',
    title: 'What moves you?',
    description: 'Pick a few genres. We’ll take it from there.',
  },
  { name: 'Your mood', title: 'Set the mood.', description: 'A feeling, an era, or a little of everything.' },
  {
    name: 'Your favorites',
    title: 'Make it yours.',
    description: 'Give us a favorite. We’ll find your next one.',
  },
] as const

export function Onboarding({ submitting, onSubmit }: OnboardingProps) {
  const [step, setStep] = useState(0)
  const [name, setName] = useState('')
  const [familiesAttempt, setFamiliesAttempt] = useState(0)
  const [familiesResult, setFamiliesResult] = useState<FamiliesResult>({ attempt: -1, list: null })
  const [selectedFamilies, setSelectedFamilies] = useState<string[]>([])
  const [selectedDecades, setSelectedDecades] = useState<number[]>([])
  const [selectedMoods, setSelectedMoods] = useState<string[]>([])
  const [seeds, setSeeds] = useState<Track[]>([])
  const headingRef = useRef<HTMLHeadingElement>(null)
  const previousStep = useRef(step)

  useEffect(() => {
    if (previousStep.current !== step) {
      headingRef.current?.focus({ preventScroll: true })
      headingRef.current?.scrollIntoView({ block: 'nearest', behavior: 'instant' })
      previousStep.current = step
    }
  }, [step])

  useEffect(() => {
    let cancelled = false
    api
      .getFamilies()
      .then((list) => {
        if (!cancelled) setFamiliesResult({ attempt: familiesAttempt, list })
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setFamiliesResult({ attempt: familiesAttempt, list: null })
        toast.error(describeError(err))
      })
    return () => {
      cancelled = true
    }
  }, [familiesAttempt])

  const currentStep = STEPS[step] ?? STEPS[0]
  const families = familiesResult.list
  const familiesLoading = familiesResult.attempt !== familiesAttempt
  const familiesFailed = !familiesLoading && families === null
  const selectedCount = selectedFamilies.length + selectedDecades.length + selectedMoods.length + seeds.length
  const groupCounts = [
    selectedFamilies.length,
    selectedDecades.length + selectedMoods.length,
    seeds.length + (name.trim() ? 1 : 0),
  ]

  const startListening = () => {
    if (submitting) return
    const trimmed = name.trim()
    const data: OnboardingRequest = {
      families: selectedFamilies,
      decades: selectedDecades,
      moods: selectedMoods,
      seed_track_ids: seeds.map((track) => track.id),
    }
    if (trimmed) data.name = trimmed
    onSubmit(data)
  }

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (submitting) return
    if (step < STEPS.length - 1) setStep((value) => value + 1)
    else startListening()
  }

  return (
    <form className="onboarding taste-onboarding" onSubmit={submit} aria-busy={submitting}>
      <header className="taste-intro">
        <p className="taste-eyebrow">
          <span /> GOOD TASTE STARTS HERE
        </p>
        <h1 className="taste-title">
          Find your
          <br />
          <em>next favorite.</em>
        </h1>
        <p className="taste-description">Less searching. More getting lost in the music.</p>
        <div className="taste-sleeve" aria-hidden="true">
          <div className="taste-sleeve__top">
            <span>CARACAL RECORDS</span>
            <span>VOL. 001</span>
          </div>
          <span className="taste-sleeve__headline">
            FOR
            <br />
            THE
            <br />
            <em>RECORD.</em>
          </span>
          <div className="taste-record">
            <div className="taste-record__label">
              <CaracalMark size={28} />
              <span>
                GOOD TASTE.
                <br />
                NO GATEKEEPING.
              </span>
              <i />
            </div>
          </div>
          <div className="taste-sleeve__bottom">
            <span>
              YOUR EARS.
              <br />
              YOUR RULES.
            </span>
            <span>
              33⅓
              <br />
              RPM
            </span>
          </div>
        </div>
        <div className="taste-intro__foot">
          <span>Independent spirit. Personal soundtrack.</span>
          <span>↗</span>
        </div>
      </header>

      <div className="taste-form">
        <nav className="taste-stepper" aria-label="Set up your listening room">
          <ol>
            {STEPS.map((item, index) => (
              <li key={item.name}>
                <button
                  type="button"
                  className={`taste-stepper__button${step === index ? ' is-current' : ''}${(groupCounts[index] ?? 0) > 0 ? ' is-complete' : ''}`}
                  aria-current={step === index ? 'step' : undefined}
                  onClick={() => setStep(index)}
                  disabled={submitting}
                >
                  <span className="taste-stepper__number">
                    {(groupCounts[index] ?? 0) > 0 && step !== index ? '✓' : `0${index + 1}`}
                  </span>
                  <span>{item.name}</span>
                </button>
              </li>
            ))}
          </ol>
        </nav>
        <div className="taste-form__intro">
          <p className="taste-eyebrow">SIDE A · YOUR FIRST SESSION</p>
          <h2 ref={headingRef} id="taste-current-step" tabIndex={-1}>
            {currentStep.title}
          </h2>
          <p className="taste-form__description">{currentStep.description}</p>
        </div>

        <fieldset
          key={step}
          className="taste-fields"
          disabled={submitting}
          aria-labelledby="taste-current-step"
        >
          <legend className="taste-sr-only">{currentStep.name}</legend>
          {step === 0 && (
            <section className="taste-step taste-step--genres" aria-label="Genres you like">
              <div className="taste-step__head">
                <h3>Your usual rotation</h3>
                <span className="taste-step__note">
                  {selectedFamilies.length
                    ? `${selectedFamilies.length} selected`
                    : 'Pick as many as you like'}
                </span>
              </div>
              {familiesLoading && families === null && (
                <div className="taste-loading" role="status">
                  <span className="taste-spinner" />
                  Finding your genres…
                </div>
              )}
              {familiesFailed && (
                <div className="taste-error" role="status">
                  <span>Genres couldn’t load. You can still get started.</span>
                  <button
                    type="button"
                    className="taste-retry"
                    onClick={() => setFamiliesAttempt((n) => n + 1)}
                  >
                    <RefreshIcon /> Try again
                  </button>
                </div>
              )}
              {families && (
                <div className="taste-chips taste-chips--genres">
                  {families.map((family) => (
                    <Chip
                      key={family.name}
                      selected={selectedFamilies.includes(family.name)}
                      onClick={() => setSelectedFamilies((prev) => toggleValue(prev, family.name))}
                    >
                      {family.name}
                    </Chip>
                  ))}
                </div>
              )}
              <p className="taste-small-note">Eclectic is a genre here. Mix it up.</p>
            </section>
          )}
          {step === 1 && (
            <>
              <section className="taste-step" aria-labelledby="taste-moods-title">
                <div className="taste-step__head">
                  <h3 id="taste-moods-title">How’s it feeling?</h3>
                  <span className="taste-step__note">
                    {selectedMoods.length ? `${selectedMoods.length} selected` : 'Follow your mood'}
                  </span>
                </div>
                <div className="taste-chips taste-chips--moods">
                  {MOODS.map((mood) => (
                    <Chip
                      key={mood}
                      selected={selectedMoods.includes(mood)}
                      onClick={() => setSelectedMoods((prev) => toggleValue(prev, mood))}
                    >
                      {mood}
                    </Chip>
                  ))}
                </div>
              </section>
              <section className="taste-step" aria-labelledby="taste-decades-title">
                <div className="taste-step__head">
                  <h3 id="taste-decades-title">Pick an era. Or a few.</h3>
                  <span className="taste-step__note">
                    {selectedDecades.length ? `${selectedDecades.length} selected` : 'Any decade'}
                  </span>
                </div>
                <div className="taste-chips taste-chips--decades">
                  {DECADES.map((decade) => (
                    <Chip
                      key={decade}
                      selected={selectedDecades.includes(decade)}
                      onClick={() => setSelectedDecades((prev) => toggleValue(prev, decade))}
                    >
                      {decade}s
                    </Chip>
                  ))}
                </div>
              </section>
            </>
          )}
          {step === 2 && (
            <>
              <section className="taste-step taste-step--songs" aria-labelledby="taste-songs-title">
                <div className="taste-step__head">
                  <h3 id="taste-songs-title">Your repeat offenders</h3>
                  <span className="taste-step__note">
                    {seeds.length} / {MAX_SEED_TRACKS}
                  </span>
                </div>
                <SeedSearch
                  seeds={seeds}
                  max={MAX_SEED_TRACKS}
                  onAdd={(track) =>
                    setSeeds((prev) =>
                      prev.length < MAX_SEED_TRACKS && !prev.some((seed) => seed.id === track.id)
                        ? [...prev, track]
                        : prev,
                    )
                  }
                  onRemove={(id) => setSeeds((prev) => prev.filter((track) => track.id !== id))}
                />
              </section>
              <div className="taste-name">
                <label htmlFor="onboarding-name">And what should we call you?</label>
                <input
                  id="onboarding-name"
                  type="text"
                  className="taste-input"
                  placeholder="Your name (optional)"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  maxLength={60}
                  autoComplete="given-name"
                />
              </div>
            </>
          )}
        </fieldset>

        <div className="taste-actions">
          <div className="taste-readiness" role="status">
            <span>
              {selectedCount
                ? `${selectedCount} ${selectedCount === 1 ? 'pick' : 'picks'} in the mix.`
                : 'No wrong answers. Every pick is optional.'}
            </span>
            <span>0{step + 1} / 03</span>
          </div>
          <div className="taste-actions__row">
            {step > 0 && (
              <button
                type="button"
                className="taste-back"
                onClick={() => setStep((value) => value - 1)}
                disabled={submitting}
              >
                <span aria-hidden="true">←</span> Back
              </button>
            )}
            <button type="submit" className="taste-submit" disabled={submitting}>
              <span>
                {submitting ? 'Finding your first track…' : step === 2 ? 'Let’s hear it' : 'Continue'}
              </span>
              {submitting ? <span className="taste-spinner" /> : <SendIcon size={22} />}
            </button>
          </div>
          {step < 2 ? (
            <button type="button" className="taste-skip" onClick={startListening} disabled={submitting}>
              {submitting ? 'Putting your session together…' : 'Skip to the music'}
            </button>
          ) : (
            <p className="taste-actions__note">Your room. Ready when you are.</p>
          )}
        </div>
      </div>
    </form>
  )
}
