import { useEffect, useState, type CSSProperties, type FormEvent } from 'react'
import * as api from '../api'
import { describeError } from '../api'
import { DECADES, MAX_SEED_TRACKS, MOODS } from '../lib/constants'
import { toggleValue } from '../lib/format'
import { toast } from '../lib/toast'
import type { Family, OnboardingRequest, Track } from '../types'
import { CaracalMascot } from './CaracalMascot'
import { Chip } from './Chip'
import { PawPrint, TailSpinner } from './Decor'
import { RefreshIcon } from './Icons'
import { SeedSearch } from './SeedSearch'

interface OnboardingProps {
  submitting: boolean
  onSubmit: (data: OnboardingRequest) => void
}

interface FamiliesResult {
  attempt: number
  list: Family[] | null
}

/** Drifting "album card" shapes behind the hero; sizes and positions are set in CSS. */
const HERO_CARDS = [1, 2, 3, 4, 5, 6] as const

function stepStyle(index: number): CSSProperties {
  return { '--i': index } as CSSProperties
}

export function Onboarding({ submitting, onSubmit }: OnboardingProps) {
  const [name, setName] = useState('')
  const [familiesAttempt, setFamiliesAttempt] = useState(0)
  const [familiesResult, setFamiliesResult] = useState<FamiliesResult>({ attempt: -1, list: null })
  const [selectedFamilies, setSelectedFamilies] = useState<string[]>([])
  const [selectedDecades, setSelectedDecades] = useState<number[]>([])
  const [selectedMoods, setSelectedMoods] = useState<string[]>([])
  const [seeds, setSeeds] = useState<Track[]>([])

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

  const families = familiesResult.list
  const familiesLoading = familiesResult.attempt !== familiesAttempt
  const familiesFailed = !familiesLoading && families === null

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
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

  return (
    <form className="onboarding" onSubmit={submit}>
      <header className="onboarding__hero hero">
        <div className="hero__bg" aria-hidden="true">
          {HERO_CARDS.map((n) => (
            <span key={n} className={`hero__card hero__card--${n}`} />
          ))}
        </div>
        <div className="hero__paws" aria-hidden="true" />
        <div className="hero__copy">
          <p className="hero__eyebrow">Your AI DJ</p>
          <h1 className="hero__title">Meet Caracal</h1>
          <p className="hero__sub muted">
            The desert cat with the tufted ears — and a long memory for what you like. A few quick picks and it
            starts spinning. Skip anything; it learns as you listen.
          </p>
        </div>
        <div className="hero__mascot">
          <CaracalMascot size={260} mood="idle" title="Caracal, the DJ" />
        </div>
      </header>

      <section className="step" style={stepStyle(0)}>
        <label className="step__title" htmlFor="onboarding-name">
          <PawPrint size={13} className="step__paw" />
          What should the DJ call you?
        </label>
        <input
          id="onboarding-name"
          type="text"
          className="input"
          placeholder="Your name (optional)"
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={60}
          autoComplete="off"
        />
      </section>

      <section className="step" style={stepStyle(1)}>
        <div className="step__head">
          <h2 className="step__title">
            <PawPrint size={13} className="step__paw" />
            Genres you like
          </h2>
          {selectedFamilies.length > 0 && <span className="muted small">{selectedFamilies.length} picked</span>}
        </div>
        {familiesLoading && families === null && (
          <p className="muted small loading-line">
            <TailSpinner size={16} />
            Loading genres…
          </p>
        )}
        {familiesFailed && (
          <div className="step__error">
            <span className="muted small">Could not load genres.</span>
            <button
              type="button"
              className="btn btn--sm"
              onClick={() => setFamiliesAttempt((n) => n + 1)}
            >
              <RefreshIcon />
              Retry
            </button>
          </div>
        )}
        {families && (
          <div className="chips">
            {families.map((family, index) => (
              <Chip
                key={family.name}
                index={index}
                selected={selectedFamilies.includes(family.name)}
                onClick={() => setSelectedFamilies((prev) => toggleValue(prev, family.name))}
                count={family.count}
              >
                {family.name}
              </Chip>
            ))}
          </div>
        )}
      </section>

      <section className="step" style={stepStyle(2)}>
        <div className="step__head">
          <h2 className="step__title">
            <PawPrint size={13} className="step__paw" />
            Decades
          </h2>
          {selectedDecades.length > 0 && <span className="muted small">{selectedDecades.length} picked</span>}
        </div>
        <div className="chips">
          {DECADES.map((decade, index) => (
            <Chip
              key={decade}
              index={index}
              selected={selectedDecades.includes(decade)}
              onClick={() => setSelectedDecades((prev) => toggleValue(prev, decade))}
            >
              {decade}s
            </Chip>
          ))}
        </div>
      </section>

      <section className="step" style={stepStyle(3)}>
        <div className="step__head">
          <h2 className="step__title">
            <PawPrint size={13} className="step__paw" />
            Moods
          </h2>
          {selectedMoods.length > 0 && <span className="muted small">{selectedMoods.length} picked</span>}
        </div>
        <div className="chips">
          {MOODS.map((mood, index) => (
            <Chip
              key={mood}
              index={index}
              selected={selectedMoods.includes(mood)}
              onClick={() => setSelectedMoods((prev) => toggleValue(prev, mood))}
            >
              {mood}
            </Chip>
          ))}
        </div>
      </section>

      <section className="step" style={stepStyle(4)}>
        <div className="step__head">
          <h2 className="step__title">
            <PawPrint size={13} className="step__paw" />A few songs you love
          </h2>
          <span className="muted small">up to {MAX_SEED_TRACKS}</span>
        </div>
        <SeedSearch
          seeds={seeds}
          max={MAX_SEED_TRACKS}
          onAdd={(track) => setSeeds((prev) => (prev.length < MAX_SEED_TRACKS ? [...prev, track] : prev))}
          onRemove={(id) => setSeeds((prev) => prev.filter((track) => track.id !== id))}
        />
      </section>

      <div className="onboarding__actions" style={stepStyle(5)}>
        <button type="submit" className="btn btn--primary btn--lg" disabled={submitting}>
          {submitting ? (
            <>
              <TailSpinner size={18} />
              Setting up…
            </>
          ) : (
            'Start listening'
          )}
        </button>
        <p className="muted small">You can change all of this later by talking to the DJ.</p>
      </div>
    </form>
  )
}
