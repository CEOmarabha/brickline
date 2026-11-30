/**
 * Whether a simulated viewer from cursor/identity.dev may sign in.
 *
 * cursor/identity.ts treats any host without CURSOR_APP_ID or VERCEL as a developer machine, so a production
 * build served anywhere else (a VPS, Render, Netlify, `next start` on a laptop exposed to a network) would
 * sign every visitor in as the simulated admin. Production builds therefore refuse it unless
 * BRICKLINE_ALLOW_SIMULATED_VIEWER=1 is set for local testing.
 */
export function simulatedViewerAllowed(
  nodeEnv: string | undefined = process.env.NODE_ENV,
  optIn: string | undefined = process.env.BRICKLINE_ALLOW_SIMULATED_VIEWER,
): boolean {
  return nodeEnv !== "production" || optIn?.trim() === "1";
}
