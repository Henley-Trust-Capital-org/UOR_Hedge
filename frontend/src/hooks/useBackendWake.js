import { createContext, useContext } from 'react'

export const BackendWakeContext = createContext({
  isBackendReady: true,
  triggerWakeCheck: () => {},
})

export function useBackendWake() {
  return useContext(BackendWakeContext)
}
