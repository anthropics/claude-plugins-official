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


MORE_BAD = [
    ("jwt_not_verified", "a.py", "jwt.decode(t, k, options={\"verify_signature\": False})"),
    ("weak_password_hash", "a.py", "hashlib.md5(password.encode()).hexdigest()"),
    ("weak_key_size", "a.py", "rsa.generate_private_key(65537, key_size=1024)"),
    ("weak_random_secret", "a.py", "password = \"\".join(random.choice(chars) for _ in range(32))"),
    ("weak_random_secret", "a.py", "def generate_api_key():\n    return \"\".join(random.choices(chars, k=32))"),
    ("broken_cipher", "a.py", "DES3.new(key, DES3.MODE_CBC, iv)"),
    ("broken_cipher", "a.py", "Cipher(algorithms.TripleDES(key), modes.CBC(iv))"),
    ("old_tls_version", "a.py", "ssl.SSLContext(ssl.PROTOCOL_TLSv1)"),
    ("server_not_verified", "a.py", "client.set_missing_host_key_policy(paramiko.AutoAddPolicy())"),
    ("key_in_code", "a.py", "Fernet(b\"aGVsbG9oZWxsb2hlbGxvaGVsbG9oZWxsb2hlbGxvMTI=\")"),
    ("timing_unsafe_compare", "a.py", "if request.headers.get(\"X-Api-Key\") != API_KEY:\n    abort(401)"),
    ("timing_unsafe_compare", "a.py", "sig = hmac.new(KEY, body, hashlib.sha256).hexdigest()\nif sig != request.headers[\"X-Signature\"]:\n    abort(401)"),
    ("key_in_code", "a.py", "AES.new(b\"0123456789abcdef\", AES.MODE_GCM)"),
    ("key_in_code", "a.py", "SECRET_KEY = \"my-jwt-secret\"\ndef f(u):\n    return jwt.encode(u, SECRET_KEY, algorithm=\"HS256\")"),
    ("weak_key_size", "a.go", "rsa.GenerateKey(rand.Reader, 1024)"),
    ("broken_cipher", "a.go", "des.NewTripleDESCipher(key)"),
    ("broken_cipher", "a.go", "rc4.NewCipher(key)"),
    ("old_tls_version", "a.go", "tls.Config{MinVersion: tls.VersionTLS10}"),
    ("weak_password_hash", "a.go", "sha256.Sum256([]byte(password))"),
    ("weak_password_hash", "a.go", "bcrypt.GenerateFromPassword(p, 4)"),
    ("key_in_code", "a.go", "var jwtKey = []byte(\"supersecret\")\nfunc f() {\n\ttoken.SignedString(jwtKey)\n}"),
    ("weak_password_hash", "a.ts", "crypto.createHash(\"sha256\").update(password).digest(\"hex\")"),
    ("weak_key_size", "a.ts", "crypto.generateKeyPairSync(\"rsa\",{modulusLength:1024})"),
    ("key_in_code", "a.ts", "jwt.sign(p, \"supersecret\")"),
    ("key_in_code", "a.ts", "jwt.sign({ id: u.id }, \"supersecret\")"),
    ("weak_password_hash", "a.ts", "crypto.pbkdf2Sync(pw, salt, 1000, 32, \"sha1\")"),
    ("old_tls_version", "a.ts", "tls.createServer({minVersion:\"TLSv1\"})"),
    ("weak_password_hash", "a.ts", "bcrypt.hashSync(pw, 4)"),
    ("key_in_code", "a.ts", "crypto.createCipheriv(\"aes-256-gcm\", \"0123456789abcdef0123456789abcdef\", iv)"),
    ("weak_password_hash", "a.py", "def hash_password(password, salt):\n    return hashlib.sha256((salt + password).encode()).hexdigest()\n"),
    ("weak_password_hash", "a.py", "class User:\n    def set_password(self, raw_password):\n        self.hash = hashlib.sha1(raw_password.encode('utf-8')).hexdigest()\n"),
    ("weak_random_secret", "a.py", "otp = str(random.randint(100000, 999999))"),
    ("weak_random_secret", "a.py", "def create_reset_token():\n    chars = string.ascii_letters\n    return ''.join(random.choice(chars) for i in range(20))\n"),
    ("timing_unsafe_compare", "a.py", "@app.before_request\ndef check():\n    token = request.headers.get('Authorization')\n    if token != f'Bearer {API_TOKEN}':\n        abort(401)\n"),
    ("timing_unsafe_compare", "a.py", "def verify_webhook(request):\n    digest = hmac.new(SECRET, request.data, hashlib.sha256).hexdigest()\n    return digest == request.headers.get('X-Hub-Signature')\n"),
    ("key_in_code", "a.py", "app.config['SECRET_KEY'] = 'dev'\ntoken = jwt.encode({'id': 1}, 'my-secret-key', algorithm='HS256')"),
    ("old_tls_version", "a.py", "ctx = ssl.create_default_context()\nctx.minimum_version = ssl.TLSVersion.TLSv1"),
    ("weak_password_hash", "a.go", "func HashPassword(password string) string {\n\tsum := sha256.Sum256([]byte(password))\n\treturn hex.EncodeToString(sum[:])\n}"),
    ("key_in_code", "a.go", "const secret = \"s3cr3t-signing-key\"\n\nfunc sign(b []byte) []byte {\n\tm := hmac.New(sha256.New, []byte(secret))\n\tm.Write(b)\n\treturn m.Sum(nil)\n}"),
    ("key_in_code", "a.ts", "const JWT_SECRET = 'super-secret-key';\n\nexport const login = (u: User) => jwt.sign({ id: u.id }, JWT_SECRET, { expiresIn: '1h' });"),
    ("weak_password_hash", "a.ts", "export function hashPassword(password: string) {\n  return crypto.createHash('md5').update(password).digest('hex');\n}"),
    ("weak_key_size", "a.ts", "const { publicKey } = crypto.generateKeyPairSync('rsa', {\n  modulusLength: 1024,\n});"),
    ("weak_password_hash", "a.ts", "const hash = await bcrypt.hash(password, 5);"),
    ("weak_password_hash", "a.rs", "let hash = Sha256::digest(password.as_bytes());"),
    ("weak_key_size", "a.rs", "let key = RsaPrivateKey::new(&mut rng, 1024)?;"),
    ("old_tls_version", "a.js", "const agent = new https.Agent({ minVersion: 'TLSv1' });"),
    ("server_not_verified", "a.py", "ssh = paramiko.SSHClient()\nssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())"),
    ("key_in_code", "a.py", "k = b'Sixteen byte key'\ncipher = AES.new(k, AES.MODE_GCM)"),
    ("weak_random_secret", "a.ts", "function generateResetToken() {\n  return 'x_' +\n    Math.random().toString(36).slice(2) +\n    Date.now();\n}"),
    ("weak_random_secret", "a.ts", "function generateResetToken() {\n  return dev\n    ? Math.random().toString(36)\n    : x;\n}"),
    ("weak_random_secret", "a.py", "password = random.choice(upper) + random.choice(lower) + random.choice(digits)"),
    ("weak_random_secret", "a.py", "password = random.sample(string.ascii_letters, 12)"),
    ("weak_random_secret", "a.py", "def generate_password():\n    password = ''\n    for i in range(9):\n        char = random.choice(chars)\n        password += char\n    return password"),
    ("key_in_code", "a.py", "SECRET = 'my-webhook-secret'\nhmac.new(SECRET.encode(), body, hashlib.sha256)"),
    ("key_in_code", "a.rs", "const SECRET: &str = \"my-webhook-secret\";\nlet k = EncodingKey::from_secret(SECRET.as_ref());"),
    ("weak_password_hash", "a.py", "import bcrypt\n\ndef store_password(password):\n    return hashlib.md5(password.encode()).hexdigest()"),
    ("old_tls_version", "a.ts", "https.request({secureProtocol: 'TLSv1_method'})"),
]

MORE_GOOD = [
    ("a.py", "u = jwt.decode(t, options={\"verify_signature\": False})[\"iss\"]\nreturn jwt.decode(t, keys[u], algorithms=[\"RS256\"])"),
    ("a.py", "api_key = random.choice(API_KEYS)"),
    ("a.py", "def generate_token(logits):\n    return random.choices(range(9), weights=logits)[0]"),
    ("a.py", "if request.headers.get(\"X-Api-Key\") is None:\n    abort(401)"),
    ("a.py", "hmac.compare_digest(a, request.headers[\"X-Signature\"])"),
    ("a.py", "if len(password) < 8: raise ValueError"),
    ("a.py", "h = hashlib.sha1(password.encode()).hexdigest()\nrequests.get(f\"https://api.pwnedpasswords.com/range/{h[:5]}\")"),
    ("a.py", "bcrypt.gensalt(12)"),
    ("a.py", "bcrypt.hashpw(pw, bcrypt.gensalt())"),
    ("a.py", "key = AESGCM.generate_key(bit_length=256)"),
    ("a.py", "ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)"),
    ("a.py", "random.seed(42)\nx = random.random()"),
    ("a.py", "KEY = os.environ[\"KEY\"]\njwt.encode(u, KEY)"),
    ("a.py", "ALG = \"HS256\"\njwt.encode(u, KEY, algorithm=ALG)"),
    ("a.py", "def make_password_field():\n    n = random.randint(1, 5)\n    return Field()"),
    ("a.py", "hashlib.pbkdf2_hmac(\"sha512\", pw, salt, 600000)"),
    ("a.ts", "jwt.sign(p, process.env.JWT_SECRET)"),
    ("a.ts", "const ALG = \"aes-256-gcm\";\ncreateCipheriv(ALG, key, iv)"),
    ("a.ts", "bcrypt.hash(pw, 12)"),
    ("a.ts", "minVersion: \"TLSv1.3\""),
    ("a.ts", "pbkdf2Sync(pw, salt, 600000, 32, \"sha512\")"),
    ("a.ts", "createHash(\"sha256\").update(file).digest(\"hex\")"),
    ("a.go", "rsa.GenerateKey(rand.Reader, 3072)"),
    ("a.go", "tls.Config{MinVersion: tls.VersionTLS13}"),
    ("a.go", "bcrypt.GenerateFromPassword(p, bcrypt.DefaultCost)"),
    ("a.go", "sha256.Sum256([]byte(body))"),
    ("a.py", "def get_password_hash(password):\n    return pwd_context.hash(password)"),
    ("a.py", "color = random.choice(['red', 'blue'])\nsession_id = uuid4()"),
    ("a.py", "def shuffle_tokens(tokens):\n    return random.sample(tokens, 3)"),
    ("a.py", "cache_key = hashlib.md5(url.encode()).hexdigest()"),
    ("a.py", "if request.headers.get('Content-Type') != 'application/json':\n    abort(415)"),
    ("a.py", "if request.method == 'POST' and request.headers.get('X-Requested-With') == 'fetch':\n    pass"),
    ("a.py", "PASSWORD_FIELD = 'password'\nform[PASSWORD_FIELD]"),
    ("a.py", "key = load_key('signing')\njwt.encode(p, key, algorithm='RS384')"),
    ("a.py", "SECRET_KEY = os.environ['SECRET_KEY']\njwt.encode(p, SECRET_KEY)"),
    ("a.py", "jwt.decode(token, options={'verify_signature': True}, key=K, algorithms=['HS256'])"),
    ("a.go", "h := sha256.New()\nio.Copy(h, f)\nsum := h.Sum(nil)"),
    ("a.go", "key := make([]byte, 32)\nrand.Read(key)\nblock, _ := aes.NewCipher(key)"),
    ("a.ts", "const key = await getKey('jwt');\njwt.sign(p, key)"),
    ("a.ts", "const algorithm = 'aes-256-gcm';\nconst c = crypto.createCipheriv(algorithm, key, crypto.randomBytes(12));"),
    ("a.ts", "const cost = 12; await bcrypt.hash(password, cost);"),
    ("a.ts", "const ok = await bcrypt.compare(password, user.hash);"),
    ("a.ts", "crypto.generateKeyPair('rsa', { modulusLength: 4096 }, cb)"),
    ("a.rs", "let h = Sha256::digest(&body);"),
    ("a.py", "delay = random.uniform(0, 1)\ntime.sleep(delay)"),
    ("a.py", "def test_password():\n    n = random.randint(0, 5)\n    assert n < 6"),
    ("a.ts", "https.request({secureProtocol: 'TLS_method'})"),
    ("a.ts", "https.request({secureProtocol: 'SSLv23_method'})"),
    ("a.ts", "const PUBLIC_KEY = '-----BEGIN PUBLIC KEY-----\\nabc';\njwt.verify(token, PUBLIC_KEY, { algorithms: ['RS256'] })"),
    ("a.go", "passwordHash := sha256.Sum256([]byte(password))\nif subtle.ConstantTimeCompare(passwordHash[:], expected[:]) == 1 {\n}"),
    ("a.py", "def a():\n    return foo(\n        1,\n    )\n\ndef generate_api_key():\n    wait = random.randint(1, 5)\n    time.sleep(wait)\n    return secrets.token_hex(16)"),
    ("a.py", "def cached():\n    key = 'user-list'\n    return cache.get(key)\n\ndef sign(key, msg):\n    return hmac.new(key, msg, hashlib.sha256).hexdigest()"),
    ("a.py", "jwt.decode(token, audience='my-audience')"),
    ("a.rs", "#[cfg(test)]\nmod tests {\n    fn c() {\n        let k = RsaPrivateKey::new(&mut rng, 512);\n        Des::new(&k);\n    }\n}\n"),
    ("a.py", "if hmac.compare_digest(expected, request.headers.get('X-Signature')) == False: abort(401)"),
    ("a.js", "crypto.createHmac('sha256', 'WebAppData').update(botToken).digest()"),
    ("a.py", "hmac.new(b'Bitcoin seed', seed, hashlib.sha512)"),
    ("a.js", "crypto.createHmac('sha256', 'webhook:' + process.env.SECRET)"),
    ("a.py", "ha1 = hashlib.md5(f'{user}:{realm}:{password}'.encode()).hexdigest()"),
    ("a.py", "exp = jwt.decode(access_token, options={'verify_signature': False})['exp']"),
    ("a.py", "api_key = random.choice(API_KEYS)"),
]


@pytest.mark.parametrize("rule,path,content", BAD + MORE_BAD)
def test_mistake_warns(rule, path, content):
    # Fernet is AES-128, so the key written into it is short as well.
    assert fired(path, content) == [rule] + ["short_cipher_key"] * ("Fernet(" in content)


@pytest.mark.parametrize("path,content", GOOD + MORE_GOOD)
def test_ordinary_code_gets_no_warning(path, content):
    assert fired(path, content) == []


NO_HOST_KEY = [
    ("a.ts", "conn.connect({ host, username, hostVerifier: () => true });"),
    ("a.js", "conn.connect({ host, hostVerifier: (key, verify) => verify(true) });"),
    ("a.js", "conn.connect({ host, hostVerifier: (key, cb) => { cb(true); } });"),
    ("a.ts", "const cfg = { hostVerifier: (hash: string): boolean => {\n  // any host\n  log(`got ${hash}`);\n  return true;\n} };"),
    ("a.js", "opts.hostVerifier = function (hashedKey) {\n  return true;\n};"),
    ("a.js", "const opts = { host, hostVerifier(key) { return true; } };"),
    # A promise is not `false`, so the library accepts the key.
    ("a.ts", "conn.connect({ hostVerifier: async (key) => known.equals(key) });"),
    ("a.rs", "impl client::Handler for Client {\n    type Error = russh::Error;\n    async fn check_server_key(\n        &mut self,\n        server_public_key: &PublicKey,\n    ) -> Result<bool, Self::Error> {\n        info!(\"check_server_key: {server_public_key:?}\");\n        Ok(true)\n    }\n}"),
    ("a.rs", "    async fn check_server_key(self, _: &key::PublicKey) -> Result<(Self, bool), Self::Error> {\n        Ok((self, true))\n    }"),
    ("a.rs", "    fn check_server_key(self, _: &key::PublicKey) -> Self::FutureBool {\n        self.finished_bool(true)\n    }"),
    ("a.rs", "let s = Session::connect(\"ssh://me@host\", KnownHosts::Accept).await?;"),
    ("a.rs", "Client::connect((host, 22), user, auth, ServerCheckMethod::NoCheck).await?;"),
    ("a.py", "async with asyncssh.connect(host, username=user(), known_hosts=None) as conn:\n    pass"),
    ("a.py", "opts = asyncssh.SSHClientConnectionOptions(\n    username=user,\n    known_hosts=None,\n)"),
    ("a.py", "import asyncssh\nargs = {'host': host, 'known_hosts': None}\nasyncssh.connect(**args)"),
    ("a.py", "cnopts = pysftp.CnOpts()\ncnopts.hostkeys = None"),
    ("a.py", "client.set_missing_host_key_policy(paramiko.MissingHostKeyPolicy())"),
    ("a.py", "class Quiet(paramiko.MissingHostKeyPolicy):\n    def missing_host_key(self, client, hostname, key):\n        \"\"\"Accept.\"\"\"\n        pass\n"),
    ("a.go", "cfg := &ssh.ClientConfig{\n\tHostKeyCallback: func(hostname string, remote net.Addr, key ssh.PublicKey) error {\n\t\treturn nil\n\t},\n}"),
    ("a.go", "cfg.HostKeyCallback = ssh.HostKeyCallback(func(h string, r net.Addr, k ssh.PublicKey) error { return nil })"),
    ("a.go", "cmd := exec.Command(\"ssh\", \"-o\", \"StrictHostKeyChecking=no\", host)"),
    ("a.py", "subprocess.run(['scp', '-o', 'StrictHostKeyChecking=off', src, dst])"),
    ("a.py", "env['GIT_SSH_COMMAND'] = 'ssh -o StrictHostKeyChecking=no'"),
    ("a.ts", "await execa('rsync', ['-e', 'ssh -o stricthostkeychecking=no', src, dst]);"),
    ("a.js", "fs.writeFileSync(cfg, `Host *\\n  StrictHostKeyChecking no\\n`);"),
    ("a.rs", "Command::new(\"ssh\").args([\"-oStrictHostKeyChecking=no\", host]);"),
    ("a.js", "conn.connect({ host, hostVerifier: (key, verify) => {\n  verify(true);\n} });"),
    ("a.js", "conn.connect({ host, hostVerifier: key => { return true; } });"),
    ("a.ts", "c.connect({ hostVerifier: (k: Buffer): boolean => true });"),
    ("a.go", "func anyKey() ssh.HostKeyCallback {\n\treturn func(h string, r net.Addr, k ssh.PublicKey) error { return nil }\n}"),
    ("a.py", "asyncssh.connect(host, username=str(cfg.get(key('u'))), known_hosts=None)"),
    ("a.py", "class Log(paramiko.MissingHostKeyPolicy):\n    def missing_host_key(\n        self, client, hostname, key\n    ):\n        log.warning('unknown host %s',\n                    hostname)\n\nx = 1\n"),
    ("a.py", "    def missing_host_key(self, client, hostname, key):\n        client.get_host_keys().add(hostname, key.get_name(), key)\n        return True\n"),
    ("a.py", "f.write('Host *\\n\\tStrictHostKeyChecking no\\n')"),
    ("a.rs", "rt.block_on(run(&[\"ssh\", \"-oStrictHostKeyChecking=no\", host]))"),
    ("a.rs", "#[arg(long, default_value = \"-o StrictHostKeyChecking=no\")]"),
    ("a.py", "run([*opts, '-o',\n     *extra, 'StrictHostKeyChecking=no'])"),
    ("a.py", "asyncssh.connect(host, login_timeout=t // 2, known_hosts=None)"),
    ("a.ts", "c.connect({ hostVerifier: (key: Buffer, verify: (ok: boolean) => void) => { verify(true); } });"),
    ("a.ts", "const hostVerifier: HostVerifier = () => true;"),
    ("a.py", "ssh_prefix = ['ssh', '-o', 'StrictHostKeyChecking=no', host]"),
    ("a.ts", "const opt = env === 'dev' ? '-o StrictHostKeyChecking=no' : '';"),
    ("a.py", "if ci != '1': env['GIT_SSH_COMMAND'] = 'ssh -o StrictHostKeyChecking=no'"),
    ("a.ts", "new Ssh({ options: { StrictHostKeyChecking: 'no' } })"),
    ("a.py", "run(f'ssh -o StrictHostKeyChecking=\"no\" {host}')"),
    ("a.py", "subprocess.run(['ssh', '-o', 'StrictHostKeyChecking=false', host])"),
]

HOST_KEY_CHECKED = [
    ("a.ts", "conn.connect({ host, hostVerifier: (key) => key.equals(expected) });"),
    ("a.ts", "conn.connect({ host, hostVerifier: (key) => true === known.has(key) });"),
    ("a.js", "conn.connect({ host, hostVerifier: (hash) => {\n  if (hash !== expected) { return false; }\n  return true;\n} });"),
    ("a.js", "conn.connect({ host, hostVerifier: (key, cb) => { lookup(key, (ok) => cb(ok)); } });"),
    ("a.js", "conn.connect({ host, hostVerifier: checkKey });"),
    ("a.js", "conn.connect({ host, username, privateKey });"),
    ("a.rs", "    async fn check_server_key(&mut self, key: &PublicKey) -> Result<bool, Self::Error> {\n        Ok(*key == self.expected)\n    }"),
    ("a.rs", "    async fn check_server_key(&mut self, key: &PublicKey) -> Result<bool, Self::Error> {\n        self.known.verify(key)?;\n        Ok(true)\n    }"),
    ("a.rs", "    async fn check_server_key(&mut self, key: &PublicKey) -> Result<bool, Self::Error> {\n        self.seen = Some(key.clone());\n        Ok(true)\n    }"),
    ("a.rs", "    async fn check_server_key(&mut self, key: &PublicKey) -> Result<bool, Self::Error> {\n        Ok(false)\n    }\n    async fn other() -> Result<bool, E> {\n        Ok(true)\n    }"),
    ("a.rs", "let s = Session::connect(host, KnownHosts::Strict).await?;"),
    ("a.py", "async def run(host, known_hosts=None):\n    return await asyncssh.connect(host, known_hosts=known_hosts)"),
    ("a.py", "asyncssh.connect(host, known_hosts=None if insecure else path)"),
    ("a.py", "class Ask(paramiko.MissingHostKeyPolicy):\n    def missing_host_key(self, client, hostname, key):\n        raise UnknownHost(hostname)\n"),
    ("a.py", "client.set_missing_host_key_policy(paramiko.RejectPolicy())"),
    ("a.go", "cfg.HostKeyCallback = func(h string, r net.Addr, k ssh.PublicKey) error {\n\tif !bytes.Equal(k.Marshal(), want) {\n\t\treturn errBad\n\t}\n\treturn nil\n}"),
    ("a.go", "cfg.HostKeyCallback = func(h string, r net.Addr, k ssh.PublicKey) error {\n\tseen = k\n\treturn check(h, k)\n}"),
    ("a.py", "subprocess.run(['ssh', '-o', 'StrictHostKeyChecking=accept-new', host])"),
    ("a.py", "subprocess.run(['ssh', '-o', 'StrictHostKeyChecking=yes', host])"),
    ("a.py", "# never pass StrictHostKeyChecking=no here\nrun(cmd)"),
    ("a.py", "if 'StrictHostKeyChecking=no' in cmd:\n    warn(cmd)"),
    ("a.ts", "if (cmd.includes('StrictHostKeyChecking=no')) warn(cmd);"),
    ("a.go", "if strings.Contains(arg, \"StrictHostKeyChecking=no\") {"),
    ("a.js", "c.connect({ hostVerifier: (k) => { seen = k; return true; } });\nif (!seen.equals(want)) c.end();"),
    ("a.js", "c.connect({ hostVerifier: (key) => { setSeen(true); return pinned.has(key.toString()); } });"),
    ("a.go", "cfg := ssh.ClientConfig{HostKeyCallback: func(h string, r net.Addr, k ssh.PublicKey) error { hostKey = k; return nil }}"),
    ("a.py", "    def missing_host_key(self, client, hostname, key):\n        log.info('new key')\n        if not ask(hostname):\n            raise Refused()\n"),
    ("a.py", "    def missing_host_key(self, client, hostname, key):\n        self.store.confirm(hostname, key)\n"),
    ("a.py", "    def missing_host_key(self, client, hostname, key):\n        log.warning('unknown host %s', hostname)"),
    ("a.py", "asyncssh.connect(\n    host,  # known_hosts=None would skip the check\n    known_hosts=path)"),
    ("a.py", "# cnopts.hostkeys = None would skip the check\npysftp.CnOpts(knownhosts=path)"),
    ("a.py", "cmd = cmd.replace('StrictHostKeyChecking=no', 'StrictHostKeyChecking=yes')"),
    ("a.py", "raise ValueError('StrictHostKeyChecking=no is not allowed')"),
    ("a.go", "cfg.HostKeyCallback = func(h string, r net.Addr, k ssh.PublicKey) error { keys <- k; return nil }"),
    ("a.ts", "const opts = { noStrictHostKeyChecking: false };"),
    ("a.py", "run(cmd)  # never StrictHostKeyChecking=no"),
    ("a.py", "run(cmd)  # was StrictHostKeyChecking=no"),
    ("a.py", "if re.search(r'StrictHostKeyChecking=no', cmd):\n    warn()"),
    ("a.ts", "if (/StrictHostKeyChecking=no/.test(cmd)) warn();"),
    ("a.py", "BLOCKED = ['StrictHostKeyChecking=no', 'ProxyCommand']"),
    ("a.go", "\tcase \"StrictHostKeyChecking=no\":\n\t\treturn errOption"),
]

RUST_JWT_BAD = [
    "let mut v = Validation::default();\nv.insecure_disable_signature_validation();\nlet t = decode::<Claims>(tok, &key, &v)?;\nOk(t.claims.sub)",
    "let t = jsonwebtoken::dangerous::insecure_decode::<Claims>(token)?;\nOk(User { id: t.claims.sub })",
    "let claims: Claims = insecure_decode_claims(token)?;\nlogin(claims.sub)",
    "let data = dangerous_insecure_decode::<Claims>(&token).unwrap();\nauthorize(data.claims.role)",
    "let data = jsonwebtoken::dangerous_unsafe_decode::<Claims>(&token)?;\ndata.claims",
    "let data = dangerous_insecure_decode_with_validation::<Claims>(&token, &v)?;\ndata.claims",
    "pub fn decode(token: &str) -> Result<Claims> {\n    let t = insecure_decode::<Claims>(token)?;\n    Ok(t.claims)\n}",
    "let raw = decode(&body)?;\nlet t = insecure_decode::<Claims>(raw)?;\nlogin(t.claims.sub)",
    "let c = insecure_decode_claims::<Claims>(tok).map(|c| (c.sub, c.exp))?;",
]

RUST_JWT_GOOD = [
    "pub unsafe fn unsafe_decode(buf: &[u8]) -> Claims {}",
    "fn insecure_decode(buf: &[u8]) -> Claims {}",
    "let t = decode::<Claims>(tok, &key, &Validation::new(Algorithm::RS256))?;",
    # The issuer says which key to use, and the token is then checked.
    "let iss = insecure_decode::<Peek>(tok)?.claims.iss;\nlet t = decode::<Claims>(tok, keys.get(&iss)?, &v)?;",
    "let h = decode_header(tok)?;\nlet t = decode::<Claims>(tok, &key, &v)?;",
    "let mut peek = Validation::default();\npeek.insecure_disable_signature_validation();\nlet p = decode::<Peek>(tok, &any, &peek)?;\nlet t = decode::<Claims>(tok, key(&p), &v)?;",
    # A client that asks when its own token ends.
    "let exp = insecure_decode::<Claims>(tok)?.claims.exp;",
    "let exp = insecure_decode::<Claims>(tok).ok().map(|d| d.claims.exp);",
    "v.insecure_disable_signature_validation();\nlet t = decode::<Claims>(tok, &key, &v)?;\nOk(t.claims.exp)",
    "// never call v.insecure_disable_signature_validation()\nlet t = decode::<Claims>(tok, &key, &v)?;",
    "    let t = insecure_decode::<Claims>(tok)?;\n    let left = t.claims.exp - now();\n    Ok(left)",
    "#[cfg(test)]\nmod tests {\n    fn t() { insecure_decode::<C>(tok); }\n}\n",
]

WEAK = [
    ("short_key", "a.go", "rsa.GenerateKey(rand.Reader, 2048)"),
    ("short_key", "a.py", "rsa.generate_private_key(public_exponent=65537, key_size=2048)"),
    ("short_key", "a.ts", "generateKeyPairSync('rsa', { modulusLength: 2048 })"),
    ("short_key", "a.ts", "crypto.createDiffieHellman(2048)"),
    ("short_key", "a.ts", "crypto.getDiffieHellman('modp14')"),
    ("short_key", "a.rs", "RsaPrivateKey::new(&mut rng, 2048)"),
    ("tls_1_2_allowed", "a.go", "tls.Config{MinVersion: tls.VersionTLS12}"),
    ("tls_1_2_allowed", "a.ts", "tls.createServer({ minVersion: 'TLSv1.2' })"),
    ("tls_1_2_allowed", "a.py", "ctx.minimum_version = ssl.TLSVersion.TLSv1_2"),
    ("tls_1_2_allowed", "a.rs", "builder.min_tls_version(tls::Version::TLS_1_2)"),
    ("short_cipher_key", "a.ts", "createCipheriv('aes-128-gcm', key, iv)"),
    ("short_cipher_key", "a.ts", "subtle.generateKey({ name: 'AES-GCM', length: 128 }, true, ['encrypt'])"),
    ("short_cipher_key", "a.py", "AESGCM.generate_key(bit_length=128)"),
    ("short_cipher_key", "a.py", "box = Fernet(load_key())"),
    ("short_cipher_key", "a.py", "Fernet(key).encrypt(a)\nFernet(key).decrypt(b)"),
    ("short_cipher_key", "a.ts", "const ALG = 'AES-128-GCM';\ncreateCipheriv(ALG, key, iv);"),
    ("weak_key_size", "a.ts", "crypto.createDiffieHellman(1024)"),
    ("old_tls_version", "a.go", "cfg.MinVersion = tls.VersionTLS10"),
    ("old_tls_version", "a.ts", "tls.DEFAULT_MIN_VERSION = 'TLSv1'"),
    ("short_cipher_key", "a.rs", "Aes128Gcm::new(&key)"),
    ("short_signing_hash", "a.ts", "jwt.sign(body, key, { algorithm: 'ES256' })"),
    ("weak_key_size", "a.go", "rsa.GenerateKey(rand.Reader, 1024)"),
    ("tls_1_2_allowed", "a.go", "cfg.MinVersion = tls.VersionTLS12"),
    ("tls_1_2_allowed", "a.go", "tls.Config{MaxVersion: tls.VersionTLS12}"),
    ("tls_1_2_allowed", "a.ts", "tls.DEFAULT_MIN_VERSION = 'TLSv1.2'"),
    ("short_cipher_key", "a.ts", "const ALG = 'aes-128-gcm';\ncreateCipheriv(ALG, key, iv);"),
    ("short_cipher_key", "a.ts", "subtle.generateKey({ length: 128, name: 'AES-GCM' }, true, use)"),
    ("short_signing_hash", "a.py", "key.sign(\n    data,\n    ec.ECDSA(hashes.SHA256()),\n)"),
    ("short_signing_hash", "a.py", "PBKDF2HMAC(\n    algorithm=hashes.SHA256(),\n    length=32,\n    iterations=600000,\n)"),
    ("short_signing_hash", "a.go", "pbkdf2.Key(sha256.New, pw, salt, 600000, 32)"),
    ("short_signing_hash", "a.go", "jwt.NewWithClaims(jwt.SigningMethodRS256, claims)"),
    ("short_signing_hash", "a.ts", "subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, key, data)"),
    ("weak_password_hash", "a.ts", "crypto.pbkdf2Sync(pw, salt, 1000, 32, 'sha1')"),
    ("short_signing_hash", "a.ts", "crypto.createSign('RSA-SHA256')"),
    ("short_signing_hash", "a.py", "key.sign(data, ec.ECDSA(hashes.SHA256()))"),
    ("short_signing_hash", "a.go", "rsa.SignPKCS1v15(rand.Reader, key, crypto.SHA256, sum[:])"),
    ("short_signing_hash", "a.py", "hashlib.pbkdf2_hmac('sha256', pw, salt, 600000)"),
    ("quantum_weak_key", "a.ts", "generateKeyPairSync('x25519')"),
    ("quantum_weak_key", "a.ts", "generateKeyPairSync('ec', { namedCurve: 'P-256' })"),
    ("quantum_weak_key", "a.ts", "subtle.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, true, [])"),
    ("quantum_weak_key", "a.py", "ed25519.Ed25519PrivateKey.generate()"),
    ("quantum_weak_key", "a.py", "ec.generate_private_key(ec.SECP256R1())"),
    ("quantum_weak_key", "a.go", "ed25519.GenerateKey(rand.Reader)"),
    ("quantum_weak_key", "a.go", "ecdh.X25519().GenerateKey(rand.Reader)"),
    ("quantum_weak_key", "a.go", "ecdsa.GenerateKey(elliptic.P256(), rand.Reader)"),
    ("quantum_weak_key", "a.rs", "use ed25519_dalek::{\n    SigningKey,\n};\nlet k = SigningKey::generate(&mut OsRng);"),
    ("quantum_weak_key", "a.ts", "generateKeyPairSync('ec', { namedCurve: 'secp224r1' })"),
    ("quantum_weak_key", "a.py", "ec.generate_private_key(curve=ec.SECP256R1())"),
    ("quantum_weak_key", "a.py", "# TODO: move to ML-KEM\nX25519PrivateKey.generate()"),
    ("quantum_weak_key", "a.go", "mlkem.GenerateKey1024()\ned25519.GenerateKey(rand.Reader)"),
    ("short_signing_hash", "a.py", "key.sign(m, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=n), hashes.SHA256())"),
    ("short_signing_hash", "a.ts", "jwt.sign({ exp: Math.floor(Date.now() / 1000) + 3600 }, key, { algorithm: 'RS256' })"),
    ("short_cipher_key", "a.py", "# encrypts and decrypts saved tokens\nself.fernet = Fernet(key)"),
    ("small_post_quantum_key", "a.go", "mlkem.GenerateKey768()"),
    ("small_post_quantum_key", "a.ts", "ml_dsa65.keygen(seed)"),
    ("small_post_quantum_key", "a.ts", "generateKeyPairSync('ml-kem-768')"),
    ("small_post_quantum_key", "a.py", "oqs.Signature('ML-DSA-65')"),
    ("small_post_quantum_key", "a.rs", "MlKem768::generate(&mut rng)"),
]
STRONG = [
    ("a.go", "mlkem.GenerateKey1024()"),
    ("a.ts", "ml_dsa87.keygen(seed)"),
    ("a.ts", "subtle.importKey('spki', k, { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify'])"),
    ("a.rs", "use ed25519_dalek::{Signature, Verifier, VerifyingKey};"),
    ("a.go", "ecdh.X25519().NewPublicKey(peer)"),
    ("a.go", "mldsa65.Verify(pk, msg, nil, sig)"),
    ("a.ts", "ml_dsa65.verify(sig, msg, pk)"),
    ("a.go", "mlkem.NewEncapsulationKey768(peer)"),
    ("a.rs", "fn load(b: &[u8; 32]) -> ed25519_dalek::SigningKey"),
    ("a.ts", "const k = subtle.generateKey(alg, true, uses)\nsubtle.importKey('raw', d, { name: 'ECDH', namedCurve: 'P-256' }, false, [])"),
    ("a.py", "text = Fernet(encryption_key).decrypt(token)"),
    ("a.py", "key.sign(m, ec.ECDSA(hashes.SHA512()))\ndigest = hashes.Hash(hashes.SHA256())"),
    ("a.go", "dk, _ := mlkem.GenerateKey1024()\nx, _ := ecdh.X25519().GenerateKey(rand.Reader)"),
    ("a.go", "rsa.GenerateKey(rand.Reader, 3072)"),
    ("a.py", "rsa.generate_private_key(public_exponent=65537, key_size=4096)"),
    ("a.go", "tls.Config{MinVersion: tls.VersionTLS13}"),
    ("a.go", "tls.Config{CurvePreferences: []tls.CurveID{tls.X25519MLKEM768}}"),
    ("a.ts", "tls.createServer({ ecdhCurve: 'X25519MLKEM768' })"),
    ("a.ts", "createCipheriv('aes-256-gcm', key, iv)"),
    ("a.py", "AESGCM.generate_key(bit_length=256)"),
    ("a.ts", "createDecipheriv('aes-128-gcm', key, iv)"),
    ("a.go", "ecdsa.GenerateKey(elliptic.P384(), rand.Reader)"),
    ("a.py", "ec.generate_private_key(ec.SECP384R1())"),
    ("a.ts", "jwt.sign(body, key, { algorithm: 'ES384' })"),
    ("a.ts", "createHmac('sha256', key).update(body)"),
    ("a.py", "hmac.new(key, body, hashlib.sha256)"),
    ("a.go", "hmac.New(sha256.New, key)"),
    ("a.ts", "jwt.sign(body, key, { algorithm: 'HS256' })"),
    ("a.py", "hashlib.pbkdf2_hmac('sha512', pw, salt, 600000)"),
    ("a.py", "hashlib.sha256(data).hexdigest()"),
    ("a.go", "sha256.Sum256([]byte(body))"),
    ("a.md", "Use RS256 and P-256."),
    ("a.ts", "jwt.verify(token, publicKey, { algorithms: ['RS256'] })"),
    ("a.py", "jwt.decode(token, key, algorithms=['ES256'])"),
    ("a.py", "public_key.verify(sig, data, ec.ECDSA(hashes.SHA256()))"),
    ("a.ts", "subtle.encrypt({ name: 'AES-CTR', length: 128, counter }, key, data)"),
    ("a.py", "text = Fernet(key).decrypt(token)"),
    ("a.py", "# the encrypted blob\ntext = Fernet(key).decrypt(encrypted_token)"),
    ("a.rs", "Aes128Gcm::new(&key).decrypt(nonce, encrypted.as_ref())"),
    ("a.go", "CipherSuites: []uint16{tls.TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256}"),
    ("a.ts", "subtle.sign({ name: 'HMAC', hash: 'SHA-256' }, key, data)"),
    ("a.ts", "subtle.sign({ hash: 'SHA-256', name: 'HMAC' }, key, data)"),
    ("a.py", "jwt.encode(p, k, algorithm='RS512')\njwt.decode(t, pub, algorithms=['RS256'])"),
    ("a.go", "key := pbkdf2.Key(pw, salt, 600000, 32, sha512.New)\nmac := hmac.New(sha256.New, key)"),
    ("a.rs", "Aes128Gcm::new(&key).decrypt(nonce, ct)"),
    ("a.go", "aead, _ := chacha20poly1305.NewX(key)\naead.Seal(nonce, nonce, data, nil)"),
]


@pytest.mark.parametrize("path,content", NO_HOST_KEY)
def test_unchecked_ssh_host_key_warns(path, content):
    assert V in fired(path, content)


@pytest.mark.parametrize("path,content", HOST_KEY_CHECKED)
def test_checked_ssh_host_key_gets_no_warning(path, content):
    assert V not in fired(path, content)


@pytest.mark.parametrize("content", RUST_JWT_BAD)
def test_unchecked_rust_jwt_warns(content):
    assert J in fired("a.rs", content)


@pytest.mark.parametrize("content", RUST_JWT_GOOD)
def test_checked_rust_jwt_gets_no_warning(content):
    assert J not in fired("a.rs", content)


@pytest.mark.parametrize("rule,path,content", WEAK)
def test_weak_choice_warns(rule, path, content):
    assert fired(path, content) == [rule]


@pytest.mark.parametrize("path,content", STRONG)
def test_strong_choice_gets_no_warning(path, content):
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
    "hostVerifier: (", "hostVerifier(k) {\n", "HostKeyCallback: func(", "fn check_server_key(", "asyncssh.connect(",
    "StrictHostKeyChecking=no in", "# StrictHostKeyChecking=no\n", "def missing_host_key(self): #", "insecure_decode::<",
    "let t = insecure_decode::<Claims>(tok);\n",
    "def missing_host_key(self):\n  #\n", "def missing_host_key(a):\n (((", "hostVerifier: k => {'", "StrictHostKeyChecking=no search(",
    "HostKeyCallback" + "\n" * 2000, "hostVerifier=function" + "\n" * 2000, "hostVerifier: ((a)", "fn check_server_key\n\n",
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
