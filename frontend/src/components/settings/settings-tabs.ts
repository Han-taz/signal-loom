export const SETTINGS_TABS = ["limits", "risk", "night", "alerts", "ai", "display"] as const;
/** The `tab` query of `/settings`. Links from other screens use these names. */
export type SettingsTab = (typeof SETTINGS_TABS)[number];
