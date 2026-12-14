# The test key

`test-jwks.json` is the public half of an RSA key pair made for this matrix. Its
private half is `../projects/third-party-auth/test-key.jwk.json`.

The pair signs offline test tokens only. The third-party auth row signs tokens
shaped like Clerk's, Firebase Auth's and Cognito's with it, and `record/compose.py`
puts the public half where the Supabase CLI puts a provider's keys. It protects
nothing, and nothing outside this matrix trusts it.
