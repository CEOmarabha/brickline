export type StorageMode = "database" | "temporary";

/** Where saves go: the app's Postgres when DATABASE_URL is set, otherwise an in-memory database that a restart empties. */
export function storageMode(databaseUrl: string | undefined = process.env.DATABASE_URL): StorageMode {
  return databaseUrl?.trim() ? "database" : "temporary";
}

/** True on a published Cursor app, where the platform sets CURSOR_APP_ID and temporary storage loses real work. */
export function onPublishedHost(appId: string | undefined = process.env.CURSOR_APP_ID): boolean {
  return Boolean(appId?.trim());
}
