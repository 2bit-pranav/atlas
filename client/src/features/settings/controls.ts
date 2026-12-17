/**
 * The parts of a Settings page drawn from settings.json (the pages are in sections/).
 *
 * The backend's `values` are flat dotted keys; this groups them into sections
 * and gives each a label, a control and a sentence of help. A key the schema
 * neither describes nor lists in HIDDEN still appears, under "Other", so a new
 * backend setting is never invisible; it just looks plainer until described.
 */

import type { ComponentType } from "react"
import type { Prefs } from "@/state/prefs"

export type Control =
  | { type: "number"; min?: number; max?: number; step?: number }
  | { type: "slider"; min: number; max: number; step: number }
  | { type: "toggle" }
  | { type: "text" }
  | { type: "textarea"; rows?: number }
  | { type: "select"; options: string[] }
  | { type: "list" }
  /** The models in the models folder, from GET /models. */
  | { type: "model" }
  /** The Exa key: write-only, saved on its own (not a settings.json value). */
  | { type: "exaKey" }
  /** A switch for a display preference kept in this browser, not in settings.json. */
  | { type: "pref"; pref: keyof Prefs }
  /** Its own control, for rows that are actions rather than values (Export, Delete all). */
  | { type: "custom"; component: ComponentType; wide?: boolean }

export interface Field {
  key: string
  label: string
  help?: string
  control: Control
}

export interface Section {
  id: string
  title: string
  /** Listed under Advanced in the nav: tuning most people never need. */
  advanced?: boolean
  groups: { title: string; fields: Field[] }[]
}

export const num = (min?: number, max?: number, step?: number): Control => ({ type: "number", min, max, step })
export const slider = (min: number, max: number, step: number): Control => ({ type: "slider", min, max, step })
export const toggle: Control = { type: "toggle" }
export const text: Control = { type: "text" }
export const pref = (key: keyof Prefs): Control => ({ type: "pref", pref: key })

/** Shown whatever settings.json holds: browser preferences and actions are not settings keys. */
export const own = (f: Field) => f.control.type === "pref" || f.control.type === "custom"
