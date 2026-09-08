import { useEffect, useState, type FormEvent } from 'react'
import * as api from '../api'
import { describeError } from '../api'
import { DECADES, MAX_SEED_TRACKS, MOODS } from '../lib/constants'
import { toggleValue } from '../lib/format'
import { toast } from '../lib/toast'
import type { Family, OnboardingRequest, Track } from '../types'
import { Chip } from './Chip'
import { CaracalMark } from './CaracalMark'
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
      <header className="onboarding__hero">
        <CaracalMark size={40} />
        <h1>Meet your DJ</h1>
        <p className="muted">
          A few quick picks so Caracal knows where to start. Skip anything — it learns as you listen.
        </p>
      </header>

      <section className="step">
        <label className="step__title" htmlFor="onboarding-name">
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

      <section className="step">
        <div className="step__head">
          <h2 className="step__title">Genres you like</h2>
          {selectedFamilies.length > 0 && <span className="muted small">{selectedFamilies.length} picked</span>}
        </div>
        {familiesLoading && families === null && <p className="muted small">Loading genres…</p>}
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
            {families.map((family) => (
              <Chip
                key={family.name}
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

      <section className="step">
        <div className="step__head">
          <h2 className="step__title">Decades</h2>
          {selectedDecades.length > 0 && <span className="muted small">{selectedDecades.length} picked</span>}
        </div>
        <div className="chips">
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

      <section className="step">
        <div className="step__head">
          <h2 className="step__title">Moods</h2>
          {selectedMoods.length > 0 && <span className="muted small">{selectedMoods.length} picked</span>}
        </div>
        <div className="chips">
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

      <section className="step">
        <div className="step__head">
          <h2 className="step__title">A few songs you love</h2>
          <span className="muted small">up to {MAX_SEED_TRACKS}</span>
        </div>
        <SeedSearch
          seeds={seeds}
          max={MAX_SEED_TRACKS}
          onAdd={(track) => setSeeds((prev) => (prev.length < MAX_SEED_TRACKS ? [...prev, track] : prev))}
          onRemove={(id) => setSeeds((prev) => prev.filter((track) => track.id !== id))}
        />
      </section>

      <div className="onboarding__actions">
        <button type="submit" className="btn btn--primary btn--lg" disabled={submitting}>
          {submitting ? 'Setting up…' : 'Start listening'}
        </button>
        <p className="muted small">You can change all of this later by talking to the DJ.</p>
      </div>
    </form>
  )
}
