// Seed the Firebase emulator through its own REST API, as an app would: two Auth users and two Firestore
// documents in user-profiles, the collection Supabase's Firebase wrapper docs read.
const auth = "http://127.0.0.1:9099/identitytoolkit.googleapis.com/v1/projects/supa/accounts";
const firestore = "http://127.0.0.1:8080/v1/projects/supa/databases/(default)/documents/user-profiles";
const headers = { "Content-Type": "application/json", Authorization: "Bearer owner" };
// The emulators start one after another: wait until both answer.
for (const url of ["http://127.0.0.1:9099/", "http://127.0.0.1:8080/"]) {
  for (let i = 0; ; i++) {
    try { await fetch(url); break; } catch (e) { if (i >= 120) throw e; await new Promise((r) => setTimeout(r, 500)); }
  }
}
for (const [email, password] of [["ada@example.com", "ada-password"], ["grace@example.com", "grace-password"]]) {
  const r = await fetch(auth, { method: "POST", headers, body: JSON.stringify({ email, password }) });
  if (!r.ok) throw new Error(`auth user ${email}: ${r.status} ${await r.text()}`);
}
for (const [id, name] of [["ada", "Ada Lovelace"], ["grace", "Grace Hopper"]]) {
  const r = await fetch(`${firestore}?documentId=${id}`, {
    method: "POST", headers, body: JSON.stringify({ fields: { name: { stringValue: name } } }),
  });
  if (!r.ok) throw new Error(`document ${id}: ${r.status} ${await r.text()}`);
}
