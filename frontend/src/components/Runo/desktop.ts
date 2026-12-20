type Commands = {
  clip: { rect: number[]; shadow: boolean }
  pointer: { active: boolean; origin: number[]; reduced: boolean; target?: number[] }
  open_studio: { models: boolean }
}

export interface Native {
  invoke(cmd: 'quit'): Promise<void>
  invoke<K extends keyof Commands>(cmd: K, args: Commands[K]): Promise<void>
}

export const native = (window as Window & { __TAURI__?: { core?: Native } }).__TAURI__?.core

export async function openStudio(models = false) {
  if (native) return native.invoke('open_studio', { models })
  window.open(models ? '/?settings=ai' : '/', '_blank', 'noopener,noreferrer')
}
