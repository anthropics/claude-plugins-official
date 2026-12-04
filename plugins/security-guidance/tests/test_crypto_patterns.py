# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""Cryptography mistakes the edit warnings catch, next to ordinary code they must leave alone."""
import time

import pytest

import security_reminder_hook as hook

T, W, B, F, H, J, K, V = (
    "timing_unsafe_compare", "weak_random_secret", "broken_cipher", "fixed_nonce",
    "hash_as_mac", "jwt_not_verified", "fallback_verification_key", "server_not_verified")


def fired(path, content):
    return [rule for rule, _ in hook.check_patterns("/p/src/" + path, content)]


BAD = [
    (T, "a.ts", """export function verifyGithub(req, res, next) {
  const expected = 'sha256=' + crypto.createHmac('sha256', SECRET).update(req.rawBody).digest('hex');
  if (req.headers['x-hub-signature-256'] !== expected) {
    return res.status(401).end();
  }
  next();
}"""),
    (T, "a.js", """app.use((req, res, next) => {
  const key = req.header('X-API-Key');
  if (key !== process.env.API_KEY) return res.sendStatus(403);
  next();
});"""),
    (T, "a.go", """func auth(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-API-Key") != apiKey {
			http.Error(w, "forbidden", 403)
			return
		}
		next.ServeHTTP(w, r)
	})
}"""),
    (T, "a.go", """	mac := hmac.New(sha256.New, secret)
	mac.Write(payload)
	expected := hex.EncodeToString(mac.Sum(nil))
	if signature != expected {
		return ErrBadSignature
	}"""),
    (T, "a.rs", """    let api_key = req.headers().get("x-api-key").and_then(|v| v.to_str().ok()).unwrap_or("");
    if api_key != state.api_key {
        return Err(StatusCode::UNAUTHORIZED);
    }"""),
    (W, "a.ts", """export function generateResetToken(): string {
  return Math.random().toString(36).substring(2) + Date.now().toString(36);
}"""),
    (W, "a.js", """const user = {
  id: 1,
  resetToken: Math.random().toString(36).slice(2),
};"""),
    (W, "a.js", """const otp = Math.floor(100000 + Math.random() * 900000).toString();"""),
    (W, "a.go", """func GenerateAPIKey(n int) string {
	b := make([]rune, n)
	for i := range b {
		b[i] = letters[rand.Intn(len(letters))]
	}
	return string(b)
}"""),
    (B, "a.js", "const c = crypto.createCipheriv('rc4', key, '');"),
    (F, "a.ts", """const IV = Buffer.alloc(12, 0);
export function encrypt(text: string) {
  const cipher = crypto.createCipheriv('aes-256-gcm', KEY, IV);
  return cipher.update(text, 'utf8', 'hex') + cipher.final('hex');
}"""),
    (F, "a.py", """from cryptography.hazmat.primitives.ciphers.aead import AESGCM

class Box:
    NONCE = b'000000000000'
    def seal(self, data):
        aesgcm = AESGCM(self.key)
        return aesgcm.encrypt(b'000000000000', data, None)
"""),
    (F, "a.go", """	gcm, err := cipher.NewGCM(block)
	if err != nil {
		return nil, err
	}
	nonce := make([]byte, gcm.NonceSize())
	return gcm.Seal(nonce, nonce, plaintext, nil), nil"""),
    (F, "a.rs", """    let cipher = Aes256Gcm::new(&key);
    let nonce = Nonce::from_slice(b"unique nonce");
    let ct = cipher.encrypt(nonce, data.as_ref())?;"""),
    (H, "a.py", """def sign_request(body):
    return hashlib.sha256((SECRET_KEY + body).encode()).hexdigest()
"""),
    (H, "a.js", """function verifySignature(payload, sig) {
  const hash = crypto.createHash('sha256').update(secret + payload).digest('hex');
  return timingSafe(hash, sig);
}"""),
    (H, "a.go", """func signature(body []byte) string {
	h := md5.New()
	h.Write([]byte(secretKey))
	h.Write(body)
	return hex.EncodeToString(h.Sum(nil))
}"""),
    (J, "a.py", "payload = jwt.decode(token, key, algorithms=['none', 'HS256'])"),
    (J, "a.py", """    header = jwt.get_unverified_header(token)
    return jwt.decode(token, PUBLIC_KEY, algorithms=[header['alg']])"""),
    (K, "a.py", """JWT_SECRET = os.getenv("JWT_SECRET", "changeme")

def current_user(token):
    return jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
"""),
    (K, "a.ts", """const secret = process.env.JWT_SECRET || 'secret';
export const verify = (t: string) => jwt.verify(t, secret);"""),
    (K, "a.go", """var jwtKey = []byte(os.Getenv("JWT_KEY"))

func parse(s string) (*jwt.Token, error) {
	return jwt.Parse(s, func(t *jwt.Token) (interface{}, error) {
		return jwtKey, nil
	})
}"""),
    (K, "a.py", """def verify(body, sig):
    key = os.environ.get("WEBHOOK_SECRET", "")
    mac = hmac.new(key.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(mac, sig)
"""),
    (V, "a.go", "transport.TLSClientConfig.InsecureSkipVerify = true"),
    (V, "a.rs", """let client = reqwest::ClientBuilder::new()
    .danger_accept_invalid_certs(true)
    .build()?;"""),
    (V, "a.go", """config := &ssh.ClientConfig{
	User:            user,
	HostKeyCallback: ssh.InsecureIgnoreHostKey(),
}"""),
    (W, "a.js", "const u = { id: 1, resetToken: Math.random().toString(36) };"),
    (W, "a.js", "const password = Array.from({ length: 12 }, () => chars[Math.floor(Math.random() * chars.length)]).join('');"),
    (W, "a.ts", "class S {\n  generateResetToken(): string {\n    return Math.random().toString(36).slice(2);\n  }\n}"),
    (W, "a.ts", "class S {\n  private async createApiKey(n: number): Promise<string> {\n    let out = '';\n    for (let i = 0; i < n; i++) {\n      out += chars[Math.floor(Math.random() * 62)];\n    }\n    return out;\n  }\n}"),
    (H, "a.ts", "class S {\n  sign(body) {\n    return crypto.createHash('sha256').update(this.secret + body).digest('hex');\n  }\n}"),
    (K, "a.py", "SECRET = os.getenv('JWT_SECRET', 'changeme')\nif not SECRET:\n    raise RuntimeError\njwt.decode(token, SECRET, algorithms=['HS256'])"),
    (F, "a.js", "const key = crypto.scryptSync('password', 'salt', 32);\nconst iv = Buffer.alloc(12, 0);\ncrypto.createCipheriv('aes-256-gcm', key, iv);"),
    (J, "a.py", "unverified_header = jwt.get_unverified_header(token)\nif key['kid'] == unverified_header['kid']: rsa_key = key\njwt.decode(token, rsa_key, algorithms=[unverified_header['alg']])"),
    (H, "a.py", "def authorize(body):\n    return hashlib.sha256((SECRET_KEY + body).encode()).hexdigest()"),
    (H, "a.js", "const authorization = createHash('sha256').update(secretKey + body).digest('hex')"),
    (T, "a.go", '\tif got := r.Header.Get("X-Hub-Signature-256"); got != want {\n\t}'),
    (F, "a.js", "const iv = Buffer.alloc(12); const c = createCipheriv('aes-256-gcm', key, iv);"),
    (F, "a.js", "const iv = Buffer.alloc(12);\ncrypto.createCipheriv(\n  'aes-256-gcm',\n  key,\n  iv,\n)"),
    (F, "a.js", "const iv = new Uint8Array(12);\ncrypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, data)"),
    (F, "a.js", "const iv = new Uint8Array(12);\ncrypto.subtle.encrypt({ iv, name: 'AES-GCM' }, key, data)"),
    (W, "a.go", "func GenerateToken(n int) string {\n\tr := rand.New(rand.NewSource(time.Now().UnixNano()))\n\tb := make([]byte, n)\n\tfor i := range b {\n\t\tb[i] = letters[r.Intn(len(letters))]\n\t}\n\treturn string(b)\n}"),
]

GOOD = [
    ("a.ts", "const id = `toast-${Math.random().toString(36).slice(2)}`;"),
    ("a.ts", "const key = Math.random().toString(); return <li key={key}/>;"),
    ("a.ts", "if (req.headers['content-type'] !== expected) return;"),
    ("a.ts", "if (!req.headers.authorization) throw new Error('no auth');"),
    ("a.ts", "const [scheme, token] = req.headers.authorization.split(' '); if (scheme !== 'Bearer') return;"),
    ("a.ts", "const etag = createHash('sha256').update(body + version).digest('hex'); if (req.headers['if-none-match'] === etag) return;"),
    ("a.ts", "if (token.type === TokenType.Comma && token.value === prev.value) next();"),
    ("a.ts", "const iv = crypto.randomBytes(12);\nconst c = crypto.createCipheriv('aes-256-gcm', key, iv);"),
    ("a.ts", "const iv = data.subarray(0, 12); createDecipheriv('aes-256-gcm', key, iv)"),
    ("a.ts", "const key = process.env.SERVICE_KEY ?? '';\nfetch(url, {headers: {authorization: key}})"),
    ("a.py", "API = os.getenv('API_URL', 'http://localhost')\nsig = hmac.new(KEY, body, 'sha256')"),
    ("a.py", "key = hashlib.sha256(f'{secret_name}:{version}'.encode()).hexdigest()"),
    ("a.py", "nonce = os.urandom(12)\nct = AESGCM(key).encrypt(nonce, data, None)"),
    ("a.py", "payload = jwt.decode(token, KEY, algorithms=['RS256'])"),
    ("a.py", "def cache_key(user):\n    return hashlib.md5(user.encode()).hexdigest()"),
    ("a.go", "nonce := make([]byte, 12)\nif _, err := io.ReadFull(rand.Reader, nonce); err != nil {\n\treturn err\n}\nout := gcm.Seal(nil, nonce, msg, nil)"),
    ("a.go", "key := os.Getenv(\"HMAC_KEY\")\nif key == \"\" {\n\tlog.Fatal(\"HMAC_KEY\")\n}\nm := hmac.New(sha256.New, []byte(key))"),
    ("a.go", "delay := time.Duration(rand.Intn(100)) * time.Millisecond"),
    ("a.go", "if resp.Header.Get(\"ETag\") == etag { return }"),
    ("a.go", "if hex.EncodeToString(h.Sum(nil)) != checksum { return errBad }"),
    ("a.rs", "let n = rng.gen_range(0..10); let x = fastrand::usize(..5);"),
    ("a.rs", "let nonce = Aes256Gcm::generate_nonce(&mut OsRng);\nlet ct = cipher.encrypt(&nonce, data)?;"),
    ("a.test.ts", "const token = Math.random().toString(36); const authToken = Math.random().toString(36)"),
    # A value that another function changed, or looked up.
    ("a.py", "nonce = derive(b'info')\nAESGCM(key).encrypt(nonce, m, None)"),
    ("a.ts", "const user = lookup(req.header('x-api-key'));\nif (user !== owner) deny();"),
    ("a.go", "role := roles[r.Header.Get(\"X-Api-Key\")]\nif role != admin {\n}"),
    ("a.py", "secret = load(os.getenv('KEY_NAME', 'main'))\nhmac.new(secret, b, 'sha256')"),
    # A counter, not a fixed nonce.
    ("a.go", "nonce := make([]byte, 12)\nbinary.BigEndian.PutUint64(nonce[4:], seq)\nout := gcm.Seal(nil, nonce, msg, nil)"),
    ("a.rs", "#[cfg(test)]\nmod tests {\n    fn c() {\n        b.danger_accept_invalid_certs(true);\n    }\n}\n"),
    ("a.ts", "const token = req.headers.authorization;\nif (token === undefined) return;"),
    ("a.ts", "const token = req.headers.authorization;\nif (token === null) return;"),
    ("a.ts", "const token = req.headers.authorization;\nif (typeof token !== 'string') return;"),
    ("a.ts", "const token = req.headers.authorization;\nif (token !== 'Bearer') return;"),
    ("a.ts", "db.insert({ password: hash, id: Math.random().toString(36) })"),
    ("a.js", "function generatePassword() {\n  if (Math.random() < 0.01) log('sampled');\n  return crypto.randomBytes(12);\n}"),
    ("a.go", "func CreateAccessToken(u string) string {\n\tdb := pool.Get(rand.Intn(5))\n\treturn db.Sign(u)\n}"),
    ("a.go", "func generateToken() string {\n\tn, err := rand.Int(\n\t\trand.Reader, big.NewInt(1000000))\n\treturn n.String()\n}"),
    ("a.go", "func GenerateOTP() string {\n\tn, _ := rand.Int(reader, max)\n\treturn n.String()\n}"),
    ("a.rs", "#[cfg(test)]\n#[allow(dead_code)]\nmod tests {\n    fn c() {\n        b.danger_accept_invalid_certs(true);\n    }\n}\n"),
    ("a.py", "salt = os.urandom(16)\nkey = hashlib.scrypt(pw, salt=salt, n=2, r=8, p=1)\nnonce = b'000000000000'\nAESGCM(key).encrypt(nonce, m, None)"),
    ("a.py", "SECRET = os.getenv('JWT_SECRET', '')\nif not SECRET:\n    raise RuntimeError\njwt.decode(t, SECRET, algorithms=['HS256'])"),
]


@pytest.mark.parametrize("rule,path,content", BAD)
def test_mistake_warns(rule, path, content):
    assert fired(path, content) == [rule]


@pytest.mark.parametrize("path,content", GOOD)
def test_ordinary_code_gets_no_warning(path, content):
    assert fired(path, content) == []


def test_test_files_get_no_warning():
    code = "const otp = Math.floor(Math.random() * 1e6).toString();"
    assert fired("a.ts", code) == [W]
    assert fired("a.test.ts", code) == fired("__tests__/a.ts", code) == []
    assert fired("__tests__\\a.ts", code) == []


@pytest.mark.parametrize("unit", [
    "x = Buffer.alloc(12)\n", "h = jwt.get_unverified_header(t)\n", "#[cfg(test)]\nmod a {\n",
    "createHmac(", "secret + ", "a::", "strings.string(", "req.headers.token == ", "\t{\n",
    "mac := hmac.New(sha256.New, k)\nsum := mac.Sum(nil)\nif a == b {}\n", "x, pass, ok := r.BasicAuth()\n",
    ".salt=salt=", "\n  .salt(salt = x)", "a.b(c)(",
])
def test_repeated_openings_stay_quick(unit):
    start = time.monotonic()
    for path in ("a.js", "a.go", "a.rs", "a.py"):
        hook.check_patterns(path, unit * (200_000 // len(unit)))
    assert time.monotonic() - start < 20


@pytest.mark.parametrize("start", ["r := rand.New(rand.NewSource(1))\n", "let r = SmallRng::seed_from_u64(1);\n"])
def test_long_words_stay_quick(start):
    begin = time.monotonic()
    for path in ("a.go", "a.rs"):
        hook.check_patterns(path, start * 40 + ("a" * 1990 + "\n" + "a$" * 995 + "\n") * 50)
    assert time.monotonic() - begin < 20
