import { useSyncExternalStore } from 'react'
import { getVolumeState, subscribeVolume, type VolumeState } from '../lib/volume'

export function useVolume(): VolumeState {
  return useSyncExternalStore(subscribeVolume, getVolumeState, getVolumeState)
}
