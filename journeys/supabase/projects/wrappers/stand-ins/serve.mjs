// Start one stand-in in the foreground, the way Supabase's wrapper CI starts it
// (supabase/wrappers wrappers/.ci/docker-compose-native.yaml), for the runner's serve step.
//   node stand-ins/serve.mjs stripe|firebase
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const project = dirname(here);
const STAND_INS = {
  stripe: ["/opt/stand-ins/stripe-mock", ["-http-port", "12111", "-https-port", "12112"], {}],
  // firebase-tools keeps its emulator downloads under $HOME/.cache; the image downloaded them into this home.
  firebase: [join(project, "node_modules/.bin/firebase"), ["emulators:start", "--only", "auth,firestore", "--project", "supa"],
    { HOME: join(project, ".firebase-home") }],
};
const [cmd, args, env] = STAND_INS[process.argv[2]];
const child = spawn(cmd, args, { cwd: project, stdio: "inherit", env: { ...process.env, ...env } });
for (const sig of ["SIGTERM", "SIGINT"]) process.on(sig, () => child.kill(sig));
child.on("exit", (code) => process.exit(code ?? 1));
