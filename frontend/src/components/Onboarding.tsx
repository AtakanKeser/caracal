import { useEffect, useState, type FormEvent } from 'react'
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
  const selectedCount = selectedFamilies.length + selectedDecades.length + selectedMoods.length + seeds.length
  const tasteGroups = [selectedFamilies.length, selectedDecades.length, selectedMoods.length, seeds.length]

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
    <form className="onboarding taste-onboarding" onSubmit={submit} aria-busy={submitting}>
      <header className="taste-intro">
        <p className="taste-eyebrow"><span /> A place for your kind of music</p>
        <h1 className="taste-title">Good music.<br /><em>Your kind.</em></h1>
        <p className="taste-description">
          Old favorites. New obsessions. A personal DJ that gets to know your taste, one song at a time.
        </p>

        <div className="taste-sleeve" aria-hidden="true">
          <div className="taste-sleeve__top"><span>CARACAL RECORDS</span><span>SIDE A / 001</span></div>
          <div className="taste-record">
            <div className="taste-record__label"><CaracalMark size={28} /><span>MADE FOR<br />YOUR EARS.</span><i /></div>
          </div>
          <div className="taste-sleeve__bottom"><span>A good place<br />to get lost.</span><span>33⅓<br />RPM</span></div>
        </div>
        <div className="taste-intro__foot"><span>Human taste. Endless discovery.</span><span>↗</span></div>
      </header>

      <div className="taste-form">
        <div className="taste-form__intro">
          <div><p className="taste-eyebrow">YOUR FIRST SESSION</p><h2>Set the tone.</h2></div>
          <span className="taste-optional">Everything is optional</span>
        </div>
        <fieldset className="taste-fields" disabled={submitting}>
          <legend className="taste-sr-only">Your music preferences</legend>
          <div className="taste-name">
            <label htmlFor="onboarding-name">First, what should we call you?</label>
            <input
              id="onboarding-name"
              type="text"
              className="taste-input"
              placeholder="Your name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={60}
              autoComplete="given-name"
            />
          </div>

          <section className="taste-step" aria-labelledby="taste-genres-title">
            <div className="taste-step__head">
              <span className={`taste-step__number${selectedFamilies.length ? ' is-picked' : ''}`} aria-hidden="true">01</span>
              <h3 id="taste-genres-title">What’s in your rotation?</h3>
              <span className="taste-step__note">{selectedFamilies.length ? `${selectedFamilies.length} selected` : 'Pick your genres'}</span>
            </div>
            {familiesLoading && families === null && (
              <div className="taste-loading" role="status"><span className="taste-spinner" />Finding your genres…</div>
            )}
            {familiesFailed && (
              <div className="taste-error" role="status">
                <span>Genres couldn’t load. You can still get started.</span>
                <button type="button" className="taste-retry" onClick={() => setFamiliesAttempt((n) => n + 1)}><RefreshIcon /> Try again</button>
              </div>
            )}
            {families && (
              <div className="taste-chips">
                {families.map((family) => (
                  <Chip key={family.name} selected={selectedFamilies.includes(family.name)} onClick={() => setSelectedFamilies((prev) => toggleValue(prev, family.name))}>
                    {family.name}
                  </Chip>
                ))}
              </div>
            )}
          </section>

          <section className="taste-step" aria-labelledby="taste-decades-title">
            <div className="taste-step__head">
              <span className={`taste-step__number${selectedDecades.length ? ' is-picked' : ''}`} aria-hidden="true">02</span>
              <h3 id="taste-decades-title">Pick an era. Or a few.</h3>
              <span className="taste-step__note">{selectedDecades.length ? `${selectedDecades.length} selected` : 'Any decade'}</span>
            </div>
            <div className="taste-chips taste-chips--decades">
              {DECADES.map((decade) => (
                <Chip key={decade} selected={selectedDecades.includes(decade)} onClick={() => setSelectedDecades((prev) => toggleValue(prev, decade))}>{decade}s</Chip>
              ))}
            </div>
          </section>

          <section className="taste-step" aria-labelledby="taste-moods-title">
            <div className="taste-step__head">
              <span className={`taste-step__number${selectedMoods.length ? ' is-picked' : ''}`} aria-hidden="true">03</span>
              <h3 id="taste-moods-title">How’s it feeling?</h3>
              <span className="taste-step__note">{selectedMoods.length ? `${selectedMoods.length} selected` : 'Follow your mood'}</span>
            </div>
            <div className="taste-chips">
              {MOODS.map((mood) => (
                <Chip key={mood} selected={selectedMoods.includes(mood)} onClick={() => setSelectedMoods((prev) => toggleValue(prev, mood))}>{mood}</Chip>
              ))}
            </div>
          </section>

          <section className="taste-step taste-step--songs" aria-labelledby="taste-songs-title">
            <div className="taste-step__head">
              <span className={`taste-step__number${seeds.length ? ' is-picked' : ''}`} aria-hidden="true">04</span>
              <h3 id="taste-songs-title">The songs you come back to.</h3>
              <span className="taste-step__note">{seeds.length} / {MAX_SEED_TRACKS}</span>
            </div>
            <SeedSearch
              seeds={seeds}
              max={MAX_SEED_TRACKS}
              onAdd={(track) => setSeeds((prev) => (prev.length < MAX_SEED_TRACKS && !prev.some((seed) => seed.id === track.id) ? [...prev, track] : prev))}
              onRemove={(id) => setSeeds((prev) => prev.filter((track) => track.id !== id))}
            />
          </section>
        </fieldset>

        <div className="taste-actions">
          <div className="taste-readiness" role="status">
            <span className="taste-readiness__bars" aria-hidden="true">{tasteGroups.map((count, i) => <i key={i} className={count ? 'is-picked' : ''} />)}</span>
            <span>{selectedCount ? `${selectedCount} ${selectedCount === 1 ? 'pick' : 'picks'}. A good place to start.` : 'Feeling adventurous? Go in with a blank slate.'}</span>
          </div>
          <button type="submit" className="taste-submit" disabled={submitting}>
            <span>{submitting ? 'Finding your first track…' : 'Find my first track'}</span>
            {submitting ? <span className="taste-spinner" /> : <SendIcon size={22} />}
          </button>
          <p className="taste-actions__note">No perfect answers. Your DJ learns as you listen.</p>
        </div>
      </div>
    </form>
  )
}
