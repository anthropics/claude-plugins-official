# Copyright 2026 Anthropic, PBC
# SPDX-License-Identifier: Apache-2.0

"""The cryptography warnings for Java, Kotlin, C#, Ruby and PHP, next to ordinary code they must leave alone."""
import time

import pytest

import crypto_languages
import patterns
import security_reminder_hook as hook


def fired(path, content):
    return [rule for rule, _ in hook.check_patterns("/p/src/" + path, content)]


S, T, R, B, N, M, J, F, P, K = (
    "server_not_verified", "timing_unsafe_compare", "weak_random_secret", "broken_cipher", "fixed_nonce",
    "hash_as_mac", "jwt_not_verified", "fallback_verification_key", "weak_password_hash", "key_in_code")

BAD = [
    # A server that is not checked.
    (S, "A.java", """TrustManager[] all = new TrustManager[] { new X509TrustManager() {
    public void checkClientTrusted(X509Certificate[] chain, String authType) {}
    public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException {
        // trust everything
    }
}};"""),
    (S, "A.java", "HostnameVerifier all = (hostname, session) -> true;"),
    (S, "A.java", "builder.hostnameVerifier((h, s) -> true);"),
    (S, "A.java", "HttpsURLConnection.setDefaultHostnameVerifier(new HostnameVerifier() {\n  public boolean verify(String hostname, SSLSession session) {\n    return true;\n  }\n});"),
    (S, "A.java", "HttpClients.custom().setSSLHostnameVerifier(NoopHostnameVerifier.INSTANCE).build();"),
    (S, "A.java", "SSLContexts.custom().loadTrustMaterial(null, (chain, type) -> true).build();"),
    (S, "A.java", 'session.setConfig("StrictHostKeyChecking", "no");'),
    (S, "A.java", 'Properties config = new Properties();\nconfig.put("StrictHostKeyChecking", "no");'),
    (S, "A.java", "ssh.addHostKeyVerifier(new PromiscuousVerifier());"),
    (S, "A.java", "public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError error) {\n    handler.proceed();\n}"),
    (S, "A.kt", "override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {}"),
    (S, "A.kt", "override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) = Unit"),
    (S, "A.kt", "val client = OkHttpClient.Builder()\n    .hostnameVerifier { _, _ -> true }\n    .build()"),
    (S, "A.kt", 'val config = Properties()\nconfig["StrictHostKeyChecking"] = "no"'),
    (S, "a.cs", "ServicePointManager.ServerCertificateValidationCallback += (sender, cert, chain, errors) => true;"),
    (S, "a.cs", "ServicePointManager.ServerCertificateValidationCallback = delegate { return true; };"),
    (S, "a.cs", "x.ServerCertificateValidationCallback = delegate (object s, X509Certificate c) { return true; };"),
    (P, "a.cs", "var h = BCrypt.HashPassword(pw, workFactor: 5);"),
    (S, "a.cs", "var handler = new HttpClientHandler\n{\n    ServerCertificateCustomValidationCallback = (message, cert, chain, errors) => true\n};"),
    (S, "a.cs", "handler.ServerCertificateCustomValidationCallback = HttpClientHandler.DangerousAcceptAnyServerCertificateValidator;"),
    (S, "a.cs", "var ssl = new SslStream(stream, false, (s, c, ch, e) => true);"),
    (S, "a.cs", "client.HostKeyReceived += (sender, e) => { e.CanTrust = true; };"),
    (S, "a.rb", "http.verify_mode = OpenSSL::SSL::VERIFY_NONE"),
    (S, "a.rb", "conn = Faraday.new(url: url, ssl: { verify: false })"),
    (S, "a.rb", "RestClient::Request.execute(method: :get, url: url, verify_ssl: false)"),
    (S, "a.rb", "HTTParty.get(url, headers: headers, verify: false)"),
    (S, "a.rb", "Net::SSH.start(host, user, verify_host_key: :never) do |ssh|"),
    (S, "a.php", "curl_setopt($ch, CURLOPT_SSL_VERIFYPEER, false);"),
    (S, "a.php", "curl_setopt_array($ch, [\n    CURLOPT_SSL_VERIFYHOST => 0,\n]);"),
    (S, "a.php", "$client = new Client(['base_uri' => $url, 'verify' => false]);"),
    (S, "a.php", "$client = new \\GuzzleHttp\\Client([\n    'timeout' => 10,\n    'verify' => false,\n]);"),
    (S, "a.php", "$r = Http::withoutVerifying()->get($url);"),
    (S, "a.php", "$ctx = stream_context_create(['ssl' => ['verify_peer' => false, 'verify_peer_name' => false]]);"),
    (S, "a.php", "wp_remote_get($url, array('sslverify' => false));"),
    # An ordinary comparison.
    (T, "A.java", """Mac mac = Mac.getInstance("HmacSHA256");
mac.init(new SecretKeySpec(secret, "HmacSHA256"));
String expected = Hex.encodeHexString(mac.doFinal(body));
if (!expected.equals(signature)) {
    throw new SecurityException("bad signature");
}"""),
    (T, "A.java", "byte[] computed = mac(body);\nMac mac = Mac.getInstance(\"HmacSHA256\");\nbyte[] expected = mac.doFinal(body);\nreturn Arrays.equals(expected, given);"),
    (T, "A.java", 'String apiKey = request.getHeader("X-API-Key");\nif (apiKey == null || !apiKey.equals(configuredKey)) {\n    response.sendError(401);\n}'),
    (T, "A.java", "String expected = hmacSha256(payload, secret);\nreturn signature.equalsIgnoreCase(expected);"),
    (T, "A.java", 'public void hook(@RequestHeader("X-Signature") String sig, @RequestBody String body) {\n    if (!sig.equals(sign(body))) return;\n}'),
    (T, "A.kt", 'val expected = "sha256=" + hmacSha256(secret, body)\nif (signature != expected) return call.respond(HttpStatusCode.Unauthorized)'),
    (T, "A.kt", 'val key = call.request.headers["X-Api-Key"]\nif (key != config.apiKey) {\n    call.respond(HttpStatusCode.Unauthorized)\n}'),
    (T, "a.cs", """using var hmac = new HMACSHA256(Encoding.UTF8.GetBytes(secret));
var hash = hmac.ComputeHash(Encoding.UTF8.GetBytes(body));
var expected = Convert.ToHexString(hmac.ComputeHash(payload));
return expected == signature;"""),
    (T, "a.cs", 'if (!context.Request.Headers.TryGetValue("X-Api-Key", out var provided))\n    return;\nif (provided != _apiKey)\n    context.Response.StatusCode = 401;'),
    (T, "a.cs", 'if (Request.Headers["X-Api-Key"] != _options.ApiKey) return Unauthorized();'),
    (T, "a.cs", "var computed = hmac.ComputeHash(data);\nreturn computed.SequenceEqual(received);"),
    (T, "a.cs", 'public IActionResult Post([FromHeader(Name = "X-Signature")] string signature)\n{\n    if (signature != Sign(body)) return Unauthorized();\n}'),
    (T, "a.cs", 'if (!context.Request.Headers.TryGetValue(APIKEYNAME, out var extractedApiKey)) return;\nif (!apiKey.Equals(extractedApiKey))\n{\n    return;\n}'),
    (T, "a.rb", "expected = \"sha256=\" + OpenSSL::HMAC.hexdigest('SHA256', secret, body)\nhalt 401 unless expected == signature"),
    (T, "a.rb", "def valid?\n  OpenSSL::HMAC.hexdigest(digest, secret, body) == signature\nend"),
    (T, "a.rb", 'head :unauthorized unless request.headers["Authorization"] == "Bearer #{ENV["TOKEN"]}"'),
    (T, "a.rb", "return head(:forbidden) if params[:token] != ENV['WEBHOOK_TOKEN']"),
    (T, "a.php", "$expected = 'sha256=' . hash_hmac('sha256', $body, $secret);\nif ($signature !== $expected) {\n    http_response_code(401);\n}"),
    (T, "a.php", "if (hash_hmac('sha256', $body, $secret) == $_SERVER['HTTP_X_SIGNATURE']) {"),
    (T, "a.php", "if ($_POST['csrf_token'] !== $_SESSION['csrf_token']) { die('bad'); }"),
    (T, "a.php", "if ($request->header('X-Api-Key') !== config('app.api_key')) { abort(401); }"),
    # An ordinary random number generator.
    (R, "A.java", "String resetToken = Long.toHexString(new Random().nextLong());"),
    (R, "A.java", """public static String generateOtp(int length) {
    Random random = new Random();
    StringBuilder sb = new StringBuilder();
    for (int i = 0; i < length; i++) {
        sb.append(random.nextInt(10));
    }
    return sb.toString();
}"""),
    (R, "A.java", "private String createSessionToken() {\n    return RandomStringUtils.randomAlphanumeric(32);\n}"),
    (R, "A.java", "user.setCode(x);\nString password = String.valueOf((int) (Math.random() * 1000000));"),
    (R, "A.kt", 'fun generatePassword(length: Int): String {\n    val chars = ('"'a'..'z'"') + (\'0\'..\'9\')\n    return (1..length).map { chars.random() }.joinToString("")\n}'),
    (R, "A.kt", "val otp = Random.nextInt(100000, 999999).toString()"),
    (R, "a.cs", "var otp = new Random().Next(100000, 999999).ToString();"),
    (R, "a.cs", """public static string GenerateToken(int length)
{
    var random = new Random();
    return new string(Enumerable.Repeat(chars, length)
        .Select(s => s[random.Next(s.Length)]).ToArray());
}"""),
    (R, "a.cs", "private static readonly Random _rng = new();\n\npublic string GeneratePassword() =>\n    new string(Enumerable.Range(0, 12).Select(_ => Chars[_rng.Next(Chars.Length)]).ToArray());"),
    (R, "a.rb", "def generate_token\n  (0...20).map { ('a'..'z').to_a[rand(26)] }.join\nend"),
    (R, "a.rb", "user.reset_token = rand(36**20).to_s(36)"),
    (R, "a.rb", "password = [*'a'..'z', *'0'..'9'].sample(12).join"),
    (R, "a.php", "$token = md5(uniqid(rand(), true));"),
    (R, "a.php", "$user->reset_token = sha1(mt_rand());"),
    (R, "a.php", "function generatePassword($length = 8) {\n    $chars = 'abc';\n    return substr(str_shuffle($chars), 0, $length);\n}"),
    (R, "a.php", "$data = ['id' => 1, 'api_key' => md5(microtime() . mt_rand())];"),
    # A broken cipher.
    (B, "A.java", 'Cipher c = Cipher.getInstance("DES/CBC/PKCS5Padding");'),
    (B, "A.java", 'Cipher c = Cipher.getInstance("AES/ECB/PKCS5Padding");'),
    (B, "A.java", 'Cipher c = Cipher.getInstance("AES");'),
    (B, "A.java", 'class C {\n    private static final String ALGORITHM = "AES";\n    byte[] run() {\n        Cipher c = Cipher.getInstance(ALGORITHM);\n    }\n}'),
    (B, "A.kt", 'val cipher = Cipher.getInstance("DESede/ECB/PKCS5Padding")'),
    (B, "A.kt", 'companion object {\n    private const val TRANSFORMATION = "AES/ECB/PKCS7Padding"\n}\nfun a() { val c = Cipher.getInstance(TRANSFORMATION) }'.replace("companion object {\n    private", "private").replace("\n}\nfun", "\nfun")),
    (B, "a.cs", "using var des = new TripleDESCryptoServiceProvider();"),
    (B, "a.cs", "using var des = DES.Create();"),
    (B, "a.cs", "aes.Mode = CipherMode.ECB;"),
    (B, "a.rb", "cipher = OpenSSL::Cipher.new('DES-EDE3-CBC')"),
    (B, "a.rb", "cipher = OpenSSL::Cipher.new('AES-256-ECB')"),
    (B, "a.php", "$c = openssl_encrypt($data, 'des-ede3-cbc', $key, 0, $iv);"),
    (B, "a.php", "$c = mcrypt_encrypt(MCRYPT_BLOWFISH, $key, $data, MCRYPT_MODE_CBC, $iv);"),
    ("aes_ecb_mode", "a.php", "$c = openssl_encrypt($data, 'aes-256-ecb', $key);"),
    # A fixed IV or nonce.
    (N, "A.java", "cipher.init(Cipher.ENCRYPT_MODE, key, new IvParameterSpec(new byte[16]));"),
    (N, "A.java", "byte[] iv = new byte[12];\nGCMParameterSpec spec = new GCMParameterSpec(128, iv);\ncipher.init(Cipher.ENCRYPT_MODE, key, spec);"),
    (N, "A.java", 'class C {\n    private static final String IV = "0123456789abcdef";\n    void f() {\n        IvParameterSpec iv = new IvParameterSpec(IV.getBytes(StandardCharsets.UTF_8));\n    }\n}'),
    (N, "A.java", 'IvParameterSpec iv = new IvParameterSpec("encryptionIntVec".getBytes("UTF-8"));'),
    (N, "A.kt", "cipher.init(Cipher.ENCRYPT_MODE, key, GCMParameterSpec(128, ByteArray(12)))"),
    (N, "A.kt", 'val iv = IvParameterSpec("0123456789abcdef".toByteArray())'),
    (N, "a.cs", "byte[] iv = new byte[16];\nusing (Aes aes = Aes.Create())\n{\n    aes.Key = key;\n    aes.IV = iv;\n}"),
    (N, "a.cs", 'aes.IV = Encoding.UTF8.GetBytes("1234567890123456");'),
    (N, "a.cs", "var nonce = new byte[12];\nusing var aesGcm = new AesGcm(key, 16);\naesGcm.Encrypt(nonce, plain, cipher, tag);"),
    (N, "a.cs", "var enc = aes.CreateEncryptor(key, new byte[16]);"),
    (N, "a.rb", "cipher = OpenSSL::Cipher.new('aes-256-cbc').encrypt\ncipher.iv = '1234567890123456'"),
    (N, "a.rb", "cipher.iv = \"\\0\" * 16"),
    (N, "a.rb", "class C\n  IV = 'abcdefghijklmnop'\n  def enc\n    cipher.iv = IV\n  end\nend"),
    (N, "a.php", "$c = openssl_encrypt($data, 'aes-256-cbc', $key, OPENSSL_RAW_DATA, '1234567890123456');"),
    (N, "a.php", "$iv = substr(hash('sha256', $secret_iv), 0, 16);\n$out = openssl_encrypt($s, $method, $key, 0, $iv);"),
    (N, "a.php", "$nonce = str_repeat(\"\\0\", 24);\n$c = sodium_crypto_secretbox($m, $nonce, $key);"),
    # A hash of a secret as a signature.
    (M, "A.java", 'private String sign(String body) {\n    return DigestUtils.sha256Hex(secretKey + body);\n}'),
    (M, "a.cs", "public string Sign(string body)\n{\n    var hash = SHA256.HashData(Encoding.UTF8.GetBytes(_secret + body));\n    return Convert.ToHexString(hash);\n}".replace("_secret", "secret")),
    (M, "a.rb", "def signature(body)\n  Digest::SHA256.hexdigest(@secret + body)\nend"),
    (M, "a.php", "$sign = md5($secret . $query);"),
    # A JWT that is not checked.
    (J, "A.java", "Claims c = Jwts.parser().setSigningKey(key).build().parseClaimsJwt(token).getBody();"),
    (J, "A.java", "JWTVerifier v = JWT.require(Algorithm.none()).build();"),
    (J, "A.kt", "JwtConsumerBuilder().setSkipSignatureVerification().build()"),
    (J, "a.cs", "var p = new TokenValidationParameters { RequireSignedTokens = false };"),
    (J, "a.cs", "SignatureValidator = (token, parameters) => new JwtSecurityToken(token),"),
    (J, "a.rb", "payload, = JWT.decode(token, nil, false)"),
    (J, "a.rb", "JWT.decode(token, nil, true, algorithm: 'none')"),
    (J, "a.php", "$claims = JWT::decode($jwt, $key, ['HS256', 'none']);"),
    # A known key when the setting is missing.
    (F, "A.java", '@Value("${jwt.secret:mySecretKey}")\nprivate String secret;'),
    (F, "A.java", 'String s = System.getenv().getOrDefault("JWT_SECRET", "changeme");'),
    (F, "A.java", 'String s = Optional.ofNullable(System.getenv("JWT_SECRET")).orElse("dev");'),
    (F, "A.kt", 'val secret = System.getenv("JWT_SECRET") ?: "secret"'),
    (F, "a.cs", 'var key = Environment.GetEnvironmentVariable("JWT_SECRET") ?? "dev-key";'),
    (F, "a.cs", 'var key = Configuration["Jwt:Key"] ?? "dev-key";'),
    (F, "a.rb", "SECRET = ENV['JWT_SECRET'] || 'secret'"),
    (F, "a.rb", "SECRET = ENV.fetch('JWT_SECRET', 'secret')"),
    (F, "a.php", "$secret = getenv('JWT_SECRET') ?: 'secret';"),
    (F, "a.php", "'secret' => env('JWT_SECRET', 'changeme'),"),
    # A fast password hash.
    (P, "A.java", "String h = DigestUtils.sha256Hex(password);"),
    (P, "A.java", 'MessageDigest md = MessageDigest.getInstance("SHA-256");\nbyte[] h = md.digest(password.getBytes(StandardCharsets.UTF_8));'),
    (P, "A.java", "return NoOpPasswordEncoder.getInstance();"),
    (P, "A.java", "KeySpec spec = new PBEKeySpec(password.toCharArray(), salt, 1000, 256);"),
    (P, "A.kt", 'val h = MessageDigest.getInstance("MD5").digest(password.toByteArray())'),
    (P, "a.cs", "var h = sha.ComputeHash(Encoding.UTF8.GetBytes(password));"),
    (P, "a.cs", "var h = SHA256.HashData(Encoding.UTF8.GetBytes(user.Password));"),
    (P, "a.cs", "var k = new Rfc2898DeriveBytes(password, salt, 1000);"),
    (P, "a.rb", "self.hash = Digest::SHA256.hexdigest(password)"),
    (P, "a.rb", "Digest::MD5.hexdigest(salt + params[:password])"),
    (P, "a.rb", "BCrypt::Password.create(pw, cost: 4)"),
    (P, "a.php", "$hash = md5($password);"),
    (P, "a.php", "$hash = sha1($salt . $_POST['password']);"),
    (P, "a.php", "$hash = hash('sha256', $password);"),
    (P, "a.php", "password_hash($p, PASSWORD_BCRYPT, ['cost' => 5]);"),
    # A key in the code.
    (K, "A.java", 'SecretKeySpec key = new SecretKeySpec("MySuperSecretKey".getBytes(), "AES");'),
    (K, "A.java", 'class J {\n    private static final String SECRET = "my-jwt-secret-value";\n    String make() {\n        return JWT.create().sign(Algorithm.HMAC256(SECRET));\n    }\n}'),
    (K, "A.java", 'class J {\n    private final String SECRET = "my-jwt-secret-value";\n    Key k() {\n        return Keys.hmacShaKeyFor(SECRET.getBytes(StandardCharsets.UTF_8));\n    }\n}'),
    (K, "A.kt", 'private const val KEY = "0123456789abcdef"\nval spec = SecretKeySpec(KEY.toByteArray(), "AES")'),
    (K, "a.cs", 'var key = new SymmetricSecurityKey(Encoding.UTF8.GetBytes("this is my secret key"));'),
    (K, "a.cs", 'class C\n{\n    private const string Secret = "this is my secret key";\n    SecurityKey K()\n    {\n        return new SymmetricSecurityKey(Encoding.ASCII.GetBytes(Secret));\n    }\n}'),
    (K, "a.cs", 'aes.Key = Encoding.UTF8.GetBytes("0123456789abcdef0123456789abcdef");'),
    (K, "a.rb", "JWT.encode(payload, 'my$ecretK3y', 'HS256')"),
    (K, "a.rb", "class T\n  SECRET = 'super-secret'\n  def make(p)\n    JWT.encode(p, SECRET, 'HS256')\n  end\nend"),
    (K, "a.php", "$jwt = JWT::encode($payload, 'example_key', 'HS512');"),
    (K, "a.php", "$key = 'my-secret-key-123';\n$jwt = JWT::encode($payload, $key, 'HS512');"),
    (K, "a.php", "$sig = hash_hmac('sha256', $data, 'my-secret-key');"),
    # Keys, TLS versions and algorithms that are weak.
    ("weak_key_size", "A.java", 'KeyPairGenerator g = KeyPairGenerator.getInstance("RSA");\ng.initialize(1024);'),
    ("short_key", "A.kt", 'val g = KeyPairGenerator.getInstance("RSA");\ng.initialize(2048)'),
    ("short_key", "A.kt", 'val g = KeyPairGenerator.getInstance("RSA")\ng.initialize(2048)'),
    ("weak_key_size", "a.cs", "using var rsa = RSA.Create(1024);"),
    ("short_key", "a.cs", "using var rsa = new RSACryptoServiceProvider(2048);"),
    ("short_key", "a.rb", "key = OpenSSL::PKey::RSA.new(2048)"),
    ("short_key", "a.php", "openssl_pkey_new(['private_key_bits' => 2048]);"),
    ("old_tls_version", "A.java", 'SSLContext c = SSLContext.getInstance("TLSv1");'),
    ("old_tls_version", "A.java", 'socket.setEnabledProtocols(new String[] {"TLSv1", "TLSv1.1"});'),
    ("tls_1_2_allowed", "A.kt", 'val c = SSLContext.getInstance("TLSv1.2")'),
    ("tls_1_2_allowed", "A.kt", "ConnectionSpec.Builder(ConnectionSpec.MODERN_TLS).tlsVersions(TlsVersion.TLS_1_2).build()"),
    ("old_tls_version", "a.cs", "ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls | SecurityProtocolType.Ssl3;"),
    ("tls_1_2_allowed", "a.cs", "options.SslProtocols = SslProtocols.Tls12 | SslProtocols.Tls13;"),
    ("old_tls_version", "a.rb", "http.ssl_version = :TLSv1"),
    ("tls_1_2_allowed", "a.rb", "ctx.min_version = OpenSSL::SSL::TLS1_2_VERSION"),
    ("old_tls_version", "a.php", "curl_setopt($ch, CURLOPT_SSLVERSION, CURL_SSLVERSION_TLSv1_0);"),
    ("tls_1_2_allowed", "a.php", "curl_setopt($ch, CURLOPT_SSLVERSION, CURL_SSLVERSION_TLSv1_2);"),
    ("short_cipher_key", "A.java", 'KeyGenerator kg = KeyGenerator.getInstance("AES");\nkg.init(128);'),
    ("short_cipher_key", "a.cs", "aes.KeySize = 128;"),
    ("short_cipher_key", "a.rb", "cipher = OpenSSL::Cipher.new('aes-128-gcm')\ncipher.encrypt"),
    ("short_cipher_key", "a.php", "$c = openssl_encrypt($d, 'aes-128-gcm', $key, 0, $iv, $tag);"),
    ("short_signing_hash", "A.java", 'Signature s = Signature.getInstance("SHA256withRSA");\ns.initSign(key);'),
    ("short_signing_hash", "A.java", 'SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256");'),
    ("short_signing_hash", "A.kt", "Jwts.builder().subject(id).signWith(key, Jwts.SIG.RS256).compact()"),
    ("short_signing_hash", "a.cs", "new SigningCredentials(key, SecurityAlgorithms.RsaSha256);"),
    ("short_signing_hash", "a.cs", "rsa.SignData(data, HashAlgorithmName.SHA256, RSASignaturePadding.Pss);"),
    ("short_signing_hash", "a.rb", "JWT.encode(payload, key, 'RS256')"),
    ("short_signing_hash", "a.rb", "key.sign(OpenSSL::Digest.new('SHA256'), data)"),
    ("short_signing_hash", "a.php", "openssl_sign($data, $sig, $key, OPENSSL_ALGO_SHA256);"),
    ("quantum_weak_key", "A.java", 'KeyPairGenerator.getInstance("Ed25519").generateKeyPair();'),
    ("quantum_weak_key", "A.kt", 'g.initialize(ECGenParameterSpec("secp256r1"))'),
    ("quantum_weak_key", "a.cs", "using var ec = ECDsa.Create(ECCurve.NamedCurves.nistP256);"),
    ("quantum_weak_key", "a.rb", "key = OpenSSL::PKey::EC.generate('prime256v1')"),
    ("quantum_weak_key", "a.php", "$pair = sodium_crypto_box_keypair();"),
    ("quantum_weak_key", "A.java", 'KeyPairGenerator.getInstance("ML-KEM-1024");\nKeyPairGenerator.getInstance("Ed25519");'),
    ("small_post_quantum_key", "A.java", "kpg.initialize(NamedParameterSpec.ML_DSA_65);"),
    ("small_post_quantum_key", "A.java", 'KeyPairGenerator.getInstance("ML-KEM-768");'),
    ("small_post_quantum_key", "a.cs", "MLKem.GenerateKey(MLKemAlgorithm.MLKem768);"),
    # Found by review: comments in call chains, aligned assignments, values in variables, fixed text before a value.
    (S, "A.java", "new OkHttpClient.Builder()\n    // accept any host name\n    .hostnameVerifier((h, s) -> true)\n    .build();"),
    (S, "a.php", "Http::timeout(5)\n    // self-signed\n    ->withoutVerifying()"),
    (T, "a.php", "if ($signature !== 'sha256=' . hash_hmac('sha256', $payload, $secret)) { die; }"),
    (T, "a.php", "$sig = $_SERVER['HTTP_X_HUB_SIGNATURE_256'];\nif ($sig !== 'sha256=' . hash_hmac('sha256', $payload, $secret)) { die; }"),
    (T, "A.java", 'String expected = hmacSha256(body, key);\nif (!signature.equals("sha256=" + expected)) throw e;'),
    (T, "A.java", "String actual = hmacSha256(body, key);\nif (!sha256.equals(actual)) throw e;"),
    (T, "a.cs", 'if (Request.Headers["Authorization"] != "Bearer " + _token) return Unauthorized();'),
    (T, "a.rb", "return if request.headers['X-Signature'] == \"sha256=\" + h"),
    (T, "a.php", "$expected  = hash_hmac('sha256', $b, $s);\nif ($signature !== $expected) { die; }"),
    (R, "a.php", "$token    = md5(uniqid(rand(), true));"),
    (R, "a.php", "$d = [\n  'api_key'   => md5(mt_rand()),\n];"),
    (N, "a.php", "$iv     = '1234567890123456';\n$c = openssl_encrypt($d, $m, $key, 0, $iv);"),
    (B, "A.java", 'class A {\n    static final String ALGO = "DES";\n    void f() {\n        Cipher c = Cipher.getInstance(A.ALGO);\n    }\n}'),
    (K, "A.java", 'class A {\n    static final String SECRET = "my-jwt-secret-value";\n    Key f() {\n        return Keys.hmacShaKeyFor(A.SECRET.getBytes());\n    }\n}'),
    (B, "a.php", "$cipher = 'des-ede3-cbc';\n$c = openssl_encrypt($d, $cipher, $key, 0, $iv);"),
    (B, "a.php", "$method = 'AES-128-ECB';\n$c = openssl_encrypt($d, $method, $key);"),
    (B, "a.rb", "ALGO = 'AES-128-ECB'\nc = OpenSSL::Cipher.new(ALGO)"),
    ("short_cipher_key", "a.php", "$cipher = 'aes-128-gcm';\n$c = openssl_encrypt($d, $cipher, $key, 0, $iv, $tag);"),
    (F, "A.kt", 'val secret = System.getenv("JWT_SECRET") ?: ""'),
    (F, "a.php", "$secret = getenv('JWT_SECRET') ?: '';"),
    (F, "a.rb", "SECRET = ENV.fetch('JWT_SECRET', '')"),
    (F, "a.cs", 'var key = Environment.GetEnvironmentVariable("JWT_SECRET") ?? string.Empty;'),
    ("old_tls_version", "a.rb", "ctx.min_version = 'TLSv1.1'"),
    ("tls_1_2_allowed", "a.cs", 'await ssl.AuthenticateAsClientAsync("host", null, SslProtocols.Tls12, false);'),
    (N, "A.java", "class C {\n    void a() {\n        for (int i = 0; i < 3; i++) run(i);\n    }\n    byte[] enc() {\n        byte[] iv = new byte[16];\n        cipher.init(Cipher.ENCRYPT_MODE, key, new IvParameterSpec(iv));\n        return concat(iv, out);\n    }\n}"),
    (R, "a.php", "function generateToken() {\n    return md5(mt_rand());\n}\n\nfunction salt() {\n    return random_bytes(16);\n}"),
    (T, "a.php", "if (!isset($_POST['token']) || $_POST['token'] !== $_SESSION['token']) { die; }"),
    (T, "A.java", 'if (request.getHeader("X-Api-Key") == null || !request.getHeader("X-Api-Key").equals(apiKey)) return;'),
    (F, "a.cs", 'var key = Environment.GetEnvironmentVariable("JWT_SECRET") ?? "";\nif (!app.Environment.IsDevelopment())\n{\n    app.UseHsts();\n}'),
    (K, "A.kt", 'class A {\n    companion object {\n        private const val SECRET = "0123456789abcdef"\n    }\n\n    fun a() = SecretKeySpec(SECRET.toByteArray(), "AES")\n}'),
    (N, "A.kt", 'class A {\n    companion object {\n        private const val IV = "0123456789abcdef"\n    }\n\n    fun a() = IvParameterSpec(IV.toByteArray())\n}'),
    ("short_cipher_key", "A.java", 'KeySpec s = new PBEKeySpec(pw, salt, 310000, 128);\nKey k = new SecretKeySpec(f.generateSecret(s).getEncoded(), "AES");'),
    (N, "a.php", "$c = openssl_encrypt(\n    $data,\n    'aes-256-cbc',\n    $key,\n    0,\n    '1234567890123456'\n);"),
    (R, "a.cs", 'Random rnd = new Random();\nstring password = "";\nfor (int i = 0; i < 8; i++) password += chars[rnd.Next(chars.Length)];'),
    (R, "a.rb", "token = ''\n8.times { token << chars[rand(62)] }"),
    (N, "A.java", "byte[] iv = new byte[12];\nGCMParameterSpec s = new GCMParameterSpec(GCM_TAG_LENGTH * 8, iv);"),
    (J, "a.rb", "a = JWT.decode(t, nil, false) # JWT.decode\nb = JWT.decode(u, nil, false)"),
    (T, "a.php", "if ($_SERVER['HTTP_AUTHORIZATION'] !== 'Bearer ' . BEARER_TOKEN) die;"),
    (S, "A.java", "HostnameVerifier v = org.apache.http.conn.ssl.SSLSocketFactory.ALLOW_ALL_HOSTNAME_VERIFIER;"),
    (K, "a.rb", "JWT.encode({ user_id: user.id, exp: 1.day.from_now.to_i }, 'my-secret-key', 'HS512')"),
    (K, "a.php", "$t = JWT::encode([\n    'sub' => $id,\n    'exp' => $exp,\n], 'my-secret-key', 'HS512');"),
    (T, "A.java", 'String apiKey = request.getHeader("X-Api-Key");\nString signature = request.getHeader("X-Signature");\nif (!apiKey.equals(configKey) || !signature.equals(expected)) return;'),
    (T, "a.php", "$token = $_POST['token'];\nif ($_POST['token'] !== $real || $_POST['api_key'] !== $key) die;"),
    (T, "a.php", "if (base64_encode(hash_hmac('sha256', $b, $s, true)) !== $sig) die;"),
    (K, "a.cs", 'var key = Encoding.ASCII.GetBytes("my super secret signing key");\nvar k = new SymmetricSecurityKey(key);'),
    (P, "a.rb", "OpenSSL::KDF.pbkdf2_hmac(password, salt: salt, iterations: 1000, length: 32, hash: 'SHA512')"),
    (P, "a.cs", "KeyDerivation.Pbkdf2(password: pw, salt: salt, prf: KeyDerivationPrf.HMACSHA512, iterationCount: 1000, numBytesRequested: 32);"),
]

GOOD = [
    ("A.java", """public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException {
    delegate.checkServerTrusted(chain, authType);
}"""),
    ("A.java", "HostnameVerifier v = (hostname, session) -> allowed.contains(hostname);"),
    ("A.java", "import org.apache.http.conn.ssl.NoopHostnameVerifier;"),
    ("A.java", 'session.setConfig("StrictHostKeyChecking", "yes");'),
    ("A.java", "public boolean verify(String hostname, SSLSession session) {\n    return hostname.equals(expected);\n}"),
    ("A.java", "// never use TrustAllStrategy.INSTANCE here\nHttpClients.createDefault();"),
    ("A.java", "public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError error) {\n    handler.cancel();\n}"),
    ("A.java", "byte[] expected = mac.doFinal(body);\nMac mac = Mac.getInstance(\"HmacSHA256\");\nreturn MessageDigest.isEqual(expected, given);"),
    ("A.java", 'String auth = request.getHeader("Authorization");\nif (auth == null || !auth.startsWith("Bearer ")) return;\nif ("".equals(auth)) return;'),
    ("A.java", 'String token = request.getParameter("page_token");\nif (token.equals(last)) return;'),
    ("A.java", "if (password.equals(confirmPassword)) save(password);"),
    ("A.java", 'if (request.getParameter("password").equals(request.getParameter("password2"))) save();'),
    ("A.java", "SecureRandom random = new SecureRandom();\nString resetToken = encode(random.generateSeed(32));"),
    ("A.java", "private String generateToken() {\n    byte[] b = new byte[32];\n    new SecureRandom().nextBytes(b);\n    return encode(b) + new Random().nextInt(3);\n}"),
    ("A.java", "long delayForToken = base + new Random().nextInt(100);"),
    ("A.java", "String token = tokens.get(new Random().nextInt(tokens.size()));"),
    ("A.java", "int index = new Random().nextInt(n);"),
    ("A.java", 'Cipher c = Cipher.getInstance("AES/GCM/NoPadding");'),
    ("A.java", 'Cipher c = Cipher.getInstance("RSA/ECB/OAEPWithSHA-256AndMGF1Padding");'),
    ("A.java", 'String kind = "AES";\nSecretKeySpec k = new SecretKeySpec(bytes, kind);\nCipher c = Cipher.getInstance("AES/CBC/PKCS5Padding");'),
    ("A.java", "byte[] iv = new byte[16];\nnew SecureRandom().nextBytes(iv);\nIvParameterSpec spec = new IvParameterSpec(iv);"),
    ("A.java", "byte[] iv = new byte[12];\nSystem.arraycopy(data, 0, iv, 0, 12);\ncipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, iv));"),
    ("A.java", "byte[] iv = Arrays.copyOf(data, 16);\ncipher.init(Cipher.DECRYPT_MODE, key, new IvParameterSpec(iv));"),
    ("A.java", "String cacheKey = DigestUtils.md5Hex(tenant + query);"),
    ("A.java", "Jws<Claims> c = Jwts.parser().verifyWith(key).build().parseSignedClaims(token);"),
    ("A.java", '@Value("${jwt.secret}")\nprivate String secret;\n@Value("${jwt.expiration:3600}")\nprivate long expiration;\n@Value("${jwt.secret:#{null}}")\nprivate String other;'),
    ("A.java", 'String url = System.getenv().getOrDefault("BASE_URL", "http://localhost");'),
    ("A.java", "String hash = new BCryptPasswordEncoder(12).encode(password);"),
    ("A.java", 'String h = DigestUtils.sha256Hex(fileContent);'),
    ("A.java", 'SecretKeySpec key = new SecretKeySpec(keyBytes, "AES");'),
    ("A.java", 'String SECRET = System.getenv("JWT_SECRET");\nAlgorithm a = Algorithm.HMAC512(SECRET);'),
    ("A.java", 'KeyPairGenerator g = KeyPairGenerator.getInstance("RSA");\ng.initialize(4096);'),
    ("A.java", 'KeyPairGenerator g = KeyPairGenerator.getInstance("EC");\ng.initialize(new ECGenParameterSpec("secp384r1"));'),
    ("A.java", 'SSLContext c = SSLContext.getInstance("TLS");'),
    ("A.java", 'SSLContext c = SSLContext.getInstance("TLSv1.3");'),
    ("A.java", 'Signature s = Signature.getInstance("SHA256withRSA");\ns.initVerify(key);'),
    ("A.java", 'KeyGenerator kg = KeyGenerator.getInstance("AES");\nkg.init(256);'),
    ("A.java", "if (parameters.getHmacKeySizeBytes() != hmacKeyBytes.size()) return false;"),
    ("A.java", 'String header = request.getHeader(HttpHeaders.AUTHORIZATION);\nif (header.equalsIgnoreCase(AUTHENTICATION_SCHEME_BASIC)) return null;'),
    ("A.java", "byte[] iv = new byte[12];\nSystem.arraycopy(\n    data, 0,\n    /* dest= */ iv, 0, 12);\nAlgorithmParameterSpec p = new IvParameterSpec(iv);"),
    ("A.java", 'parameters.init(new ECGenParameterSpec("secp256r1"));'),
    ("A.java", 'Signature s = Signature.getInstance("ML-DSA-65");\ns.initVerify(key);'),
    ("A.java", 'KeyPairGenerator.getInstance("ML-KEM-1024");\nKeyPairGenerator.getInstance("X25519");'),
    ("A.java", "static final int[] TABLE = { 1, 2, 3, 4 };"),
    ("a.cs", "int written = HMACSHA256.HashData(key, data, destination);\nif (written != HMACSHA256.HashSizeInBytes) throw new Exception();"),
    ("a.cs", "byte[] ret = new byte[n];\nm_chacha20.Encrypt(ret, 0, n);"),
    ("a.cs", "switch (prf)\n{\n    case KeyDerivationPrf.HMACSHA1:\n        return 20;\n}"),
    ("a.rb", "config = { :SSLVerifyClient => OpenSSL::SSL::VERIFY_NONE }"),
    ("a.rb", 'context.key = "certs/server.key"'),
    ("a.php", "if (defined('STREAM_CRYPTO_METHOD_TLSv1_2_CLIENT')) { return; }"),
    ("A.kt", "fun equalsHeader(a: String, b: String) = a == b"),
    ("A.kt", "val colour = palette.random()"),
    ("A.kt", "val iv = ByteArray(12)\nSecureRandom().nextBytes(iv)\ncipher.init(mode, key, GCMParameterSpec(128, iv))"),
    ("A.kt", 'val token = SecureRandom().let { r -> ByteArray(32).also(r::nextBytes) }'),
    ("A.kt", 'val secret = System.getenv("JWT_SECRET") ?: error("JWT_SECRET is not set")'),
    ("a.cs", "handler.ServerCertificateCustomValidationCallback = (m, cert, chain, errors) => errors == SslPolicyErrors.None;"),
    ("a.cs", "return CryptographicOperations.FixedTimeEquals(hmac.ComputeHash(data), given);"),
    ("a.cs", 'if (Request.Headers["X-Api-Key"] == "") return BadRequest();'),
    ("a.cs", 'if (string.IsNullOrEmpty(Request.Headers["Authorization"])) return Unauthorized();'),
    ("a.cs", "var token = Convert.ToHexString(RandomNumberGenerator.GetBytes(32));"),
    ("a.cs", "var index = new Random().Next(10);"),
    ("a.cs", "if (mode == CipherMode.ECB) throw new NotSupportedException();"),
    ("a.cs", "switch (mode)\n{\n    case CipherMode.ECB:\n        throw new NotSupportedException();\n}"),
    ("a.cs", "var iv = new byte[16];\nArray.Copy(full, iv, 16);\naes.IV = iv;"),
    ("a.cs", "var nonce = new byte[12];\nRandomNumberGenerator.Fill(nonce);\naesGcm.Encrypt(nonce, plain, cipher, tag);"),
    ("a.cs", "public byte[] IV { get; set; }\nbyte[] IV = new byte[16];"),
    ("a.cs", "aes.GenerateIV();\nvar iv = aes.IV;"),
    ("a.cs", "var p = new TokenValidationParameters { ValidateIssuerSigningKey = true, RequireSignedTokens = true };"),
    ("a.cs", 'var key = Environment.GetEnvironmentVariable("JWT_SECRET") ?? throw new InvalidOperationException("JWT_SECRET");'),
    ("a.cs", "var k = new Rfc2898DeriveBytes(password, salt, 600000, HashAlgorithmName.SHA512);"),
    ("a.cs", 'new SymmetricSecurityKey(Encoding.UTF8.GetBytes(Configuration["Jwt:Key"]));'),
    ("a.cs", "var etag = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(body)));"),
    ("a.cs", "ServicePointManager.SecurityProtocol &= ~SecurityProtocolType.Tls;"),
    ("a.cs", "if (stream.SslProtocol == SslProtocols.Tls12) Log();"),
    ("a.rb", "http.verify_mode = OpenSSL::SSL::VERIFY_PEER"),
    ("a.rb", "http.verify_mode = verify ? OpenSSL::SSL::VERIFY_PEER : OpenSSL::SSL::VERIFY_NONE"),
    ("a.rb", "validate :name, verify: false"),
    ("a.rb", "ActiveSupport::SecurityUtils.secure_compare(expected, signature)"),
    ("a.rb", "return if params[:token].nil? || params[:token] == ''"),
    ("a.rb", "token = SecureRandom.hex(32)"),
    ("a.rb", "password = chars.sample(12, random: SecureRandom).join"),
    ("a.rb", "api_key = api_keys.sample"),
    ("a.rb", "sleep(rand(5)) # token refresh"),
    ("a.rb", "cipher = OpenSSL::Cipher.new('aes-256-gcm')\ncipher.encrypt\niv = cipher.random_iv"),
    ("a.rb", "cipher.iv = data[0, 12]"),
    ("a.rb", "cache_key = Digest::MD5.hexdigest(namespace + key)"),
    ("a.rb", "header = JWT.decode(token, nil, false).last\nJWT.decode(token, key_for(header['kid']), true, algorithm: 'RS256')"),
    ("a.rb", "SECRET = ENV.fetch('JWT_SECRET')"),
    ("a.rb", "PATH = ENV['JWT_KEY_PATH'] || 'config/jwt.pem'"),
    ("a.rb", "BCrypt::Password.create(password)"),
    ("a.rb", "JWT.encode(payload, ENV['JWT_SECRET'], 'HS512')"),
    ("a.rb", "JWT.encode(payload, \"#{prefix}-key-text\", 'HS512')"),
    ("a.php", "curl_setopt($ch, CURLOPT_SSL_VERIFYPEER, true);\ncurl_setopt($ch, CURLOPT_SSL_VERIFYHOST, 2);"),
    ("a.php", "$rules = ['verify' => false];"),
    ("a.php", "if (hash_equals($expected, $signature)) { return true; }"),
    ("a.php", "if ($_POST['token'] == '') { return; }"),
    ("a.php", "if ($_POST['password'] !== $_POST['confirm_password']) { return; }"),
    ("a.php", "if ($_POST['password'] != $_POST['password2']) { return; }"),
    ("a.php", "$token = bin2hex(random_bytes(32));"),
    ("a.php", "$id = uniqid('el_');"),
    ("a.php", "$c = openssl_encrypt($data, 'aes-256-gcm', $key, 0, $iv, $tag);"),
    ("a.php", "$iv = random_bytes(16);\n$c = openssl_encrypt($data, 'aes-256-cbc', $key, 0, $iv);"),
    ("a.php", "$iv = substr($data, 0, 16);\n$p = openssl_decrypt($d, 'aes-256-cbc', $key, 0, $iv);"),
    ("a.php", "$etag = md5($path . $mtime);"),
    ("a.php", "$claims = JWT::decode($jwt, new Key($key, 'HS256'));"),
    ("a.php", "'secret' => env('JWT_SECRET'),\n'ttl' => env('JWT_TTL', 60),"),
    ("a.php", "$hash = password_hash($password, PASSWORD_DEFAULT);"),
    ("a.php", "$hash = sha1($password);\n$prefix = substr($hash, 0, 5);\n$url = 'https://api.pwnedpasswords.com/range/' . $prefix;"),
    ("a.php", "$sig = hash_hmac('sha256', $data, $secret);"),
    ("a.php", "curl_setopt($ch, CURLOPT_SSLVERSION, CURL_SSLVERSION_TLSv1_3);"),
    ("a.php", "$p = openssl_decrypt($d, 'aes-128-cbc', $key, 0, $iv);"),
    # Found by review.
    ("a.php", "$password = $_POST['password'];\n$password2 = $_POST['password2'];\nif ($password !== $password2) { die; }"),
    ("A.java", 'String password = request.getParameter("password");\nString again = request.getParameter("password2");\nif (!password.equals(again)) return;'),
    ("a.php", "$key = 'some-cache-key';\nfunction sign($data, $key) {\n    return hash_hmac('sha256', $data, $key);\n}"),
    ("a.rb", "secret = 'test-value'\ndef token(payload, secret)\n  JWT.encode(payload, secret, 'HS512')\nend"),
    ("A.java", 'class A {\n    String key = "display-key";\n    Key sign(String key) {\n        return Keys.hmacShaKeyFor(key.getBytes());\n    }\n}'),
    ("a.rb", "ctx.min_version = 'TLSv1.3'"),
    ("a.rb", "conn = { ssl: { min_version: 'TLSv1.3' } }"),
    ("a.cs", "bool isTls12 = stream.SslProtocol == SslProtocols.Tls12;"),
    ("a.cs", "if (p >= SslProtocols.Tls12) Log();"),
    ("a.cs", "if ((p & (SslProtocols.Tls | SslProtocols.Tls11)) != 0) throw new Exception();"),
    ("a.cs", "bool ok = p != SslProtocols.Tls;"),
    ("a.cs", "var nonce = new byte[12];\nforeach (var m in ms)\n{\n    aesGcm.Encrypt(nonce, m, c, t);\n    Increment(nonce);\n}"),
    ("a.rb", "key = ENV.fetch('JWT_SECRET', '')\nraise 'not set' if key.empty?"),
    ("A.java", "public void checkServerTrusted(X509Certificate[] c, String a) { " + "/" * 60 + "\n    delegate.checkServerTrusted(c, a);\n}"),
    ("a.php", "$h = hash_hmac('sha256', BOT_TOKEN, 'WebAppData', true);"),
    ("A.java", 'Key k = new SecretKeySpec("Bitcoin seed".getBytes(), "HmacSHA512");'),
    ("A.java", "KeySpec s = new PBEKeySpec(password.toCharArray(), salt, 210000, 128);"),
    ("A.java", "class A {\n    SecureRandom random = new SecureRandom();\n    String make() {\n        String token = Long.toHexString(random.nextLong());\n        return token;\n    }\n    long jitter() {\n        Random random = new Random();\n        return random.nextLong();\n    }\n}"),
    ("a.php", "$iv = substr(hash('sha256', random_bytes(16)), 0, 16);\n$c = openssl_encrypt($d, 'aes-256-cbc', $key, 0, $iv);"),
    ("a.php", "$sig = $_SERVER['HTTP_X_SIGNATURE'];\nif (strlen($sig) !== strlen($expected)) return false;\nreturn hash_equals($sig, $expected);"),
    ("A.java", '@Value("${jwt.public-key:classpath:keys/public.pem}")\nprivate Resource publicKey;'),
    ("A.java", 'String token = request.getHeader("X-Auth-Token");\nif (tokenService.validate(token) != TokenStatus.VALID) return;'),
    ("a.rb", "return if User.find_by(reset_token: params[:reset_token]) == current_user"),
    ("A.java", 'class A {\n    static final String ALGORITHM = "AES";\n    void f() {\n        Cipher c = Cipher.getInstance(ALGORITHM + "/GCM/NoPadding");\n    }\n}'),
    ("A.java", 'class A {\n    void f() {\n        String algorithm = "AES";\n        KeyGenerator.getInstance(algorithm);\n    }\n    Cipher open(String algorithm) {\n        return Cipher.getInstance(algorithm);\n    }\n}'),
    ("a.rb", "secure_compare(::Digest::SHA256.hexdigest(password), ::Digest::SHA256.hexdigest(ENV['SIDEKIQ_PASSWORD']))"),
    ("a.php", "$h = password_hash(base64_encode(hash('sha384', $password, true)), PASSWORD_DEFAULT);"),
    ("A.java", "class A {\n    static final SecureRandom SECURE_RANDOM = new SecureRandom();\n    static String generatePassword() {\n        return RandomStringUtils.random(20, 0, 0, true, true, null, SECURE_RANDOM);\n    }\n}"),
    ("A.kt", "val sessionToken = Uuid.random().toString()"),
    ("A.java", 'String apiKey = request.getHeader("X-Api-Key");\nif (Objects.equals(mode, other) && apiKey != null) go();'),
    ("a.cs", 'var name = stream.SslProtocol switch { SslProtocols.Tls11 => "1.1", SslProtocols.Tls12 => "1.2" };'),
    ("A.java", "if (verifyHmac(payload, signature) != VerifyResult.SUCCESS) throw e;"),
    # bcrypt hashes the password it is compared with.
    ("a.rb", "if user && BCrypt::Password.new(user.password_digest) == params[:password]\n  sign_in\nend"),
    # A key that is checked, and settings that are not keys.
    ("A.kt", 'val secret = System.getenv("JWT_SECRET") ?: ""\nrequire(secret.isNotBlank()) { "JWT_SECRET is not set" }'),
    ("A.kt", 'val secret = System.getenv("JWT_SECRET") ?: ""\ncheck(secret.isNotEmpty())'),
    ("a.php", "$secret = getenv('JWT_SECRET') ?: '';\nif (strlen($secret) < 32) { throw new Exception('no key'); }"),
    ("a.php", "$secret = getenv('JWT_SECRET') ?: '';\nif (mb_strlen($secret, '8bit') < 32) { throw new Exception('no key'); }"),
    ("build.gradle.kts", 'keyAlias = System.getenv("SIGNING_KEY_ALIAS") ?: "release"'),
    ("A.java", '@Value("${jwt.secret:${JWT_SECRET}}")\nprivate String secret;'),
    ("A.kt", '@Value("\\${jwt.secret:\\${JWT_SECRET}}")\nprivate lateinit var secret: String'),
]

BAD += [
    # Next to the ordinary code above.
    (T, "a.rb", "stored = BCrypt::Password.new(user.password_digest)\nsign_in if user.token == params[:token]"),
    (T, "a.rb", "if BCrypt::Password.new(user.password_digest) == params[:password] && user.token == params[:token]\nend"),
    (T, "a.cs", 'string apiKey = Request.Headers["X-Api-Key"];\nif (apiKey != _apiKey) return Unauthorized();'),
    (T, "a.cs", 'app.MapGet("/", ctx => ctx.Request.Headers["X-Api-Key"] == options.ApiKey);'),
    (F, "A.java", '@Value("${jwt.secret:${app.name}-secret}")\nprivate String secret;'),
    (T, "a.rb", "ok if BCrypt::Password.new(h).checksum == params[:token]"),
    (N, "a.cs", "byte[] iv = new byte[16];\nvar c = aes.EncryptCbc( plaintext, iv );"),
    (F, "A.java", '@Value("${jwt.secret:${JWT_SECRET:changeme}}")\nprivate String secret;'),
    (F, "A.java", '@Value("${jwt.secret:mySecretKey}")\nprivate String secret;'),
    (N, "a.php", "$iv = '1234567890123456';\n$c = openssl_encrypt(\n                        $data,\n                        'aes-256-cbc',\n                        $key,\n                        0,\n                        $iv\n);"),
]


@pytest.mark.parametrize("rule,path,content", BAD)
def test_mistake_warns_once(rule, path, content):
    assert fired(path, content).count(rule) == 1


@pytest.mark.parametrize("path,content", GOOD)
def test_ordinary_code_gets_no_warning(path, content):
    assert fired(path, content) == []


@pytest.mark.parametrize("path", [
    "FooTest.java", "FooIT.java", "FooSpec.kt", "Foo.Tests/A.cs", "FooTests.cs", "spec/a_spec.rb", "test_a.rb", "FooTest.php", "foo_spec.php",
    "src/test/java/A.java", "src/androidTest/java/A.kt", "C:\\p\\Foo.Tests\\A.cs"])
def test_test_files_get_no_warning(path):
    for rule, _, content in BAD:
        assert rule == "aes_ecb_mode" or rule not in fired(path, content)


@pytest.mark.parametrize("path", ["Contest.java", "HmacKeySpec.java", "HmacKeySpec.kt", "Latest.cs", "contest.rb", "Manifest.php", "Audit.kt", "latest_test/a.rb"])
def test_names_that_only_look_like_tests_are_checked(path):
    assert S in fired(path, "VERIFY_NONE; curl_setopt($c, CURLOPT_SSL_VERIFYPEER, 0); v = OpenSSL::SSL::VERIFY_NONE; "
                            "TrustAllStrategy.INSTANCE; X.DangerousAcceptAnyServerCertificateValidator;")


def test_the_languages_keep_the_rules_they_share():
    names = {p["ruleName"] for p in patterns.CRYPTO_PATTERNS}
    assert {p["ruleName"] for p in crypto_languages.LANGUAGE_CRYPTO_PATTERNS} == names


def test_each_language_has_its_own_functions_in_the_advice():
    text = dict(hook.check_patterns("/p/a.php", "$token = md5(uniqid());"))["weak_random_secret"]
    assert "random_bytes" in text and "crypto/rand" not in text


@pytest.mark.parametrize("ext", ["java", "kt", "cs", "rb", "php"])
@pytest.mark.parametrize("unit", [
    "a = ", "hmac(", "x.equals(", "new Random(", "Mac.getInstance(", "$token = ", "ENV['JWT_SECRET'", "JWT.decode(a, ", "(",
    "new byte[16] ", "openssl_encrypt($a, ", "hash_hmac('a', ", "public static String generateToken(", "{ 0x00, ", "SslProtocols.",
    "a.b.c.d ", "checkServerTrusted(", "\n    a = \"x\";", "if (a == hmac(b)) ", "=> ", "'verify' ", "Http::", "def a\n  rand(1)\n",
    "String token = new Random().nextInt();\n", "byte[] iv = new byte[16];\n", "String k = hmac(x);\n", "* ", "# ", "// a\n", "{11111111111111111111111111111111", "{ 1111 ", "0x00, 0x00",
    "((((", "a(b(c(d", "/* ", "request.getHeader('X-Token') == ", "openssl_encrypt(a(b(c", "sodium_crypto_aead_x_encrypt(a(b(", "$a = $b . ", "  \n", "password_hash(", "checkServerTrusted(a) ", "onReceivedSslError(", "x = 'DES', ",
    "SslProtocols = a | ", "Cipher.getInstance(A.B.", "public static x y z ", "$x = 'a' . ", "'a' . 'b' . ", "req.headers.get(", "delegate (", "/", "/*"])
def test_repeated_text_stays_quick(ext, unit):
    started = time.monotonic()
    # A line too long to be written by hand is not looked at.
    line = unit * (1900 // len(unit))
    fired("a." + ext, (line + "\n") * (50_000 // len(line)))
    assert time.monotonic() - started < 3


@pytest.mark.parametrize("ext", ["java", "kt", "cs", "rb", "php"])
@pytest.mark.parametrize("call", [
    "openssl_encrypt", "openssl_decrypt", "hash_pbkdf2", "sodium_crypto_aead_x_encrypt", "hash_hmac", "JWT.decode", "OpenSSL::HMAC.digest",
    "new PBEKeySpec", "new IvParameterSpec", "new Rfc2898DeriveBytes", "pbkdf2_hmac", "aes.EncryptCbc", "checkServerTrusted", "$client->request"])
@pytest.mark.parametrize("inside", ["$a,", "f($a),", "'a' =>", "a.b()", ""])
def test_a_call_over_many_indented_lines_stays_quick(ext, call, inside):
    lines = "".join(" " * 60 + inside + "\n" for _ in range(8))
    text = "$a = 'x';\n$b = 'y';\n" + (call + "(\n" + lines + ");\n") * 20
    started = time.monotonic()
    fired("a." + ext, text)
    assert time.monotonic() - started < 3
