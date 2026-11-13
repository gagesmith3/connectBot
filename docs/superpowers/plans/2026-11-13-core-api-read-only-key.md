# Core API Read-Only Key Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A machine client can read the Connect Core API with an `X-API-Key`, and the server itself refuses every non-GET request made with that key.

**Architecture:** A key is a random 256-bit hex string whose SHA-256 is stored in a new `api_keys` table, following the header-Pi device-token pattern. `Router::guard()` handles a request carrying `X-API-Key` on its own path, before any session is touched. While a key is active, `CurrentUser` answers from the key without starting a session, and `Db::write()` refuses to open.

**Tech Stack:** PHP 8.3.30 (Laragon), MariaDB 11.8.8 `iwt_db`, no test framework: verification is a `bin/check-*.php` script, as elsewhere in this tree.

**Spec:** `e:\connectBot\docs\superpowers\specs\2026-11-13-connectbot-v2-design.md` (Phase 1).

## Global Constraints

- Run PHP only as `E:\laragon\bin\php\php-8.3.30-Win32-vs16-x64\php.exe` (below: `$PHP`). The `php` on PATH is production's.
- Apache serves `e:\laragon\www` directly, branch `beta`: an edit there is live on save. All work happens in the worktree `E:\wt\laragon-core-api-key` on branch `core-api-key`. Nothing in `e:\laragon\www` changes before Task 7.
- `e:\laragon\www` has 16 uncommitted files of unrelated work. Never stage, edit or revert them. The branch must not touch any of them (`.claude/CLAUDE.md` and `.claude/skills/database/SKILL.md` are among them, so doc edits to those two happen in Task 7, in the main tree, uncommitted).
- Creating the `api_keys` table and merging into `beta` each need the owner's go-ahead at the time (Task 7).
- Never print a key, a key hash, or any `.env` value. Never restart Apache. Never touch `e:\xampp\htdocs` (8080).
- A session starts only through `CurrentUser::start()`. `connectCoreAPI/` must not reference `Connect\Support\ApiKey` or the session.
- The key is honoured only on the `/api/v1` mount, only for `GET` and `HEAD`.
- `manage_roles` and `manage_groups` can never be granted to a key.
- Commits go on `core-api-key` only, conventional style (`feat(api): …`), ending with `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`.

## Review Focus

- **The key store fails (database down) during lookup** → the request ends 5xx; it never falls through to a session and never succeeds. (Task 3)
- **Header sent as `x-api-key`, or padded with spaces** → matched case-insensitively and trimmed; a padded valid key works. (Task 3)
- **A request carries both a valid key and a `CONNECTBETA` cookie** → the key path wins and no session starts. (Task 4)
- **A malformed key value (wrong length, non-hex, 10 KB)** → 401 without consulting the store. (Task 3)
- **A stored `permissions` value that is not a JSON list of strings** → read as no grants, not a fatal error. (Task 2)

## File Structure

| File | Responsibility |
|---|---|
| Create `bin/sql/api-keys.sql` | The table and the `connect_rw` grant |
| Create `bin/apply-api-keys.php` | Applies that SQL as the admin credential |
| Create `connectCoreAPI/src/Platform/ApiKeyStore.php` | Interface: look a key up by hash |
| Create `connectCoreAPI/src/Platform/ApiKeyRepository.php` | `api_keys` reads and writes |
| Create `connectCoreAPI/src/WriteRefused.php` | Exception thrown when the write handle is refused |
| Modify `connectCoreAPI/src/Db.php` | `refuseWrites()` / `allowWrites()` / `writesRefused()` |
| Create `src/Support/ApiKey.php` | The request's key principal (web tier, like `CurrentUser`) |
| Modify `src/Http/Router.php` | `mount()` flag, key path in `guard()`, per-dispatch reset |
| Modify `public/index.php` | `/api/v1` accepts keys |
| Modify `src/Support/CurrentUser.php` | Answers from the key when one is active |
| Create `bin/issue-api-key.php` | Mint, re-issue, revoke |
| Create `bin/check-api-keys.php` | The self-check, no database |
| Modify `views/pages/myIWT/api/core.php` | One line in the API console's rules list |

---

### Task 1: Worktree and the failing check script

**Files:**
- Create: `E:\wt\laragon-core-api-key` (worktree), `bin/check-api-keys.php`

**Interfaces:**
- Produces: `bin/check-api-keys.php [--check]`, printing `ok` / `FAIL` lines in the style of `bin/check-header-telemetry.php` and exiting 1 under `--check` when any line FAILs. Later tasks add sections to it.

- [ ] **Step 1: Create the worktree**

```bash
cd /e/laragon/www
git worktree add /e/wt/laragon-core-api-key -b core-api-key beta
cp -r vendor /e/wt/laragon-core-api-key/vendor
cp .env /e/wt/laragon-core-api-key/.env
```

`vendor/` and `.env` are gitignored, so the worktree has neither. The copied optimized autoloader resolves new classes through its PSR-4 fallback; no `composer dump-autoload` is needed, here or in the main tree.

- [ ] **Step 2: Write `bin/check-api-keys.php` with its harness and Section A (the guard matrix)**

Harness decisions:
- First statement after bootstrap is `ob_start()`, flushed at exit. `CurrentUser::start()` calls `session_start()`, which fails once output has been sent.
- `Request` has a private constructor; build one the way `bin/compute-parity.php` does, by setting `$_SERVER['REQUEST_METHOD']`, `$_SERVER['REQUEST_URI']`, `$_GET`, and `$_SERVER['HTTP_X_API_KEY']` (unset it for a no-key request), then `Request::capture()`.
- A fake store class in the script implements `ApiKeyStore`, holds `hash => ['name' => …, 'permissions' => […]]`, counts calls in a public `$lookups`, and can be told to throw.
- Fixed test key: `str_repeat('ab', 32)` (64 lowercase hex). It is not a real key.
- Every dispatch runs `RequestMeter::record()`. If it complains about a missing storage directory in the worktree, create the directory `config/app.php` names under `paths`; do not point it at the main tree.
- A14 observes the refusal by having `triesWrite` copy `Db::writesRefused()` into a public static on the stub before it calls `Db::write()`.
- Stub controller class in the script, `CheckApiKeysStub`, with `ok(Request): Response` returning `Response::json(['login' => CurrentUser::login(), 'guest' => CurrentUser::isGuest(), 'canGated' => CurrentUser::can('equipment_repair_edit'), 'canGroup' => CurrentUser::can('equipment_repair_edit', 't', 'g')])` and `triesWrite(Request): Response` calling `Db::write()`.
- Stub routes mounted at `/api/v1` with `acceptsApiKeys: true`:

```php
['GET',    '/open',         [CheckApiKeysStub::class, 'ok'],          Permissions::PUBLIC_ACCESS],
['GET',    '/signed',       [CheckApiKeysStub::class, 'ok'],          Permissions::AUTHENTICATED],
['GET',    '/gated',        [CheckApiKeysStub::class, 'ok'],          'equipment_repair_edit'],
['GET',    '/admin',        [CheckApiKeysStub::class, 'ok'],          'manage_roles'],
['GET',    '/tries-write',  [CheckApiKeysStub::class, 'triesWrite'],  Permissions::AUTHENTICATED],
['POST',   '/signed',       [CheckApiKeysStub::class, 'ok'],          Permissions::AUTHENTICATED],
['PUT',    '/signed',       [CheckApiKeysStub::class, 'ok'],          Permissions::AUTHENTICATED],
['PATCH',  '/signed',       [CheckApiKeysStub::class, 'ok'],          Permissions::AUTHENTICATED],
['DELETE', '/signed',       [CheckApiKeysStub::class, 'ok'],          Permissions::AUTHENTICATED],
['POST',   '/open',         [CheckApiKeysStub::class, 'ok'],          Permissions::PUBLIC_ACCESS],
```

- A second router mounts `[['GET', '/page', [CheckApiKeysStub::class, 'ok'], Permissions::AUTHENTICATED]]` at `/web` with `acceptsApiKeys` left at its default.

Section A cases, in this order (key cases first, because the no-key case starts a session). Each asserts status, and `reason` in the decoded problem body where given:

| # | Request | Store | Expect |
|---|---|---|---|
| A1 | valid key, `GET /open` | key, no grants | 200 |
| A2 | valid key, `GET /signed` | key, no grants | 200; body `login` = `svc:connectbot`, `guest` = false, `canGroup` = false |
| A3 | valid key, `HEAD /signed` | key, no grants | 200 |
| A4 | valid key, `GET /gated` | key, no grants | 403, `reason` = `key-permission` |
| A5 | valid key, `GET /gated` | key, grants `['equipment_repair_edit']` | 200; body `canGated` = true |
| A6 | valid key, `GET /admin` | key, grants `['manage_roles']` | 403, `reason` = `key-permission` |
| A7 | valid key, `POST`, `PUT`, `PATCH`, `DELETE /signed` | key | each 403, `reason` = `read-only-key` |
| A8 | valid key, `POST /open` | key | 403, `reason` = `read-only-key` |
| A9 | unknown key (64 hex, not in store), `GET /signed` | key | 401, `reason` = `invalid-api-key` |
| A10 | unknown key, `GET /open` | key | 401, `reason` = `invalid-api-key` |
| A11 | malformed values: `''`, `'abc'`, 64 chars with a `G`, 10,000 × `a` | key | each 401, and `$lookups` unchanged |
| A12 | valid key padded `"  <key>  "`, `GET /signed` | key | 200 |
| A13 | valid key, `GET /signed`, store throws `RuntimeException` | throws | status ≥ 500 |
| A14 | valid key, `GET /tries-write` | key | 500; `Db::writesRefused()` was true inside the dispatch |
| A15 | valid key plus `$_COOKIE['CONNECTBETA'] = 'x'`, `GET /signed` | key | 200 |
| A16 | after all of the above | | `session_status() === PHP_SESSION_NONE` |
| A17 | valid key, `GET /web/page` on the second router | key | 401, and `$lookups` unchanged |
| A18 | no key, `GET /signed` | key | 401, no `reason` key in the body; `Db::writesRefused()` is false afterwards |

- [ ] **Step 3: Run it and confirm it fails**

Run: `cd /e/wt/laragon-core-api-key && $PHP bin/check-api-keys.php --check`
Expected: a fatal error naming a missing class or interface (`ApiKeyStore`).

- [ ] **Step 4: Commit**

```bash
git add bin/check-api-keys.php
git commit -m "test(api): failing self-check for read-only API keys"
```

### Task 2: The table, the store and the repository

**Files:**
- Create: `bin/sql/api-keys.sql`, `bin/apply-api-keys.php`, `connectCoreAPI/src/Platform/ApiKeyStore.php`, `connectCoreAPI/src/Platform/ApiKeyRepository.php`
- Test: `bin/check-api-keys.php` (new Section B)

**Interfaces:**
- Produces:

```php
namespace Connect\Api\Platform;

interface ApiKeyStore
{
    /** @return array{name:string, permissions:list<string>}|null  null when unknown or revoked */
    public function findActiveByHash(string $keyHash): ?array;
}

final class ApiKeyRepository extends \Connect\Api\Repository implements ApiKeyStore
{
    public function findActiveByHash(string $keyHash): ?array;
    /** Insert, or replace an existing name's hash and grants and clear revokedAt. */
    public function issue(string $name, string $keyHash, array $permissions, string $at): void;
    /** @return bool false when no key has that name */
    public function revoke(string $name, string $at): bool;
    /** @return list<string> anything that is not a JSON list of strings reads as [] */
    public static function decodePermissions(string $stored): array;
}
```

- [ ] **Step 1: Add Section B to the check script (pure, no database)**

`ApiKeyRepository::decodePermissions()` cases: `'["a","b"]'` → `['a','b']`; `'[]'` → `[]`; `''`, `'not json'`, `'{"a":1}'`, `'[1,2]'`, `'"a"'` → `[]`; `'["a",1,"b"]'` → `['a','b']`.

- [ ] **Step 2: Run and confirm Section B fails**

Run: `$PHP bin/check-api-keys.php --check`
Expected: fatal error, `ApiKeyRepository` not found.

- [ ] **Step 3: Write `bin/sql/api-keys.sql`**

```sql
CREATE TABLE IF NOT EXISTS `api_keys` (
  `keyName`     VARCHAR(40) NOT NULL,
  `keyHash`     CHAR(64) NOT NULL,
  `permissions` TEXT NOT NULL,
  `issuedAt`    DATETIME NOT NULL,
  `revokedAt`   DATETIME NULL,
  PRIMARY KEY (`keyName`),
  UNIQUE KEY `uq_api_keys_hash` (`keyHash`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

GRANT SELECT, INSERT, UPDATE ON `iwt_db`.`api_keys` TO 'connect_rw'@'%';
```

Head it with a comment block in the style of `bin/sql/header-devices.sql`: what the table is, that `permissions` is a JSON list of global permission keys, that there is no DELETE because a key is retired by `revokedAt`, and that `bin/apply-api-keys.php` applies it.

- [ ] **Step 4: Write `bin/apply-api-keys.php`**

Same shape as `bin/apply-header-devices.php`: require `tbd/userSystem/lib/db.php`, strip `--` comments, run each statement through `iwt_db_connect()`, print `ok` per statement, then print the `connect_rw` grant line for `api_keys`. Do not run it in this task.

- [ ] **Step 5: Write `ApiKeyStore` and `ApiKeyRepository`**

`findActiveByHash` reads through `selectOne()` (the `connect_ro` handle) with `WHERE keyHash = :hash AND revokedAt IS NULL LIMIT 1` and decodes `permissions`. `issue` is one `INSERT … ON DUPLICATE KEY UPDATE` setting `keyHash`, `permissions`, `issuedAt` and `revokedAt = NULL`. `revoke` is one `UPDATE … SET revokedAt = :at WHERE keyName = :name` and returns whether a row matched.

- [ ] **Step 6: Run and confirm Section B passes**

Run: `$PHP bin/check-api-keys.php --check`
Expected: Section B lines all `ok`; the script then dies in Section A on a missing `ApiKey` class.

- [ ] **Step 7: Commit**

```bash
git add bin/sql/api-keys.sql bin/apply-api-keys.php connectCoreAPI/src/Platform/ApiKeyStore.php connectCoreAPI/src/Platform/ApiKeyRepository.php bin/check-api-keys.php
git commit -m "feat(api): api_keys table and repository"
```

### Task 3: The key principal, the write refusal and the router guard

**Files:**
- Create: `src/Support/ApiKey.php`, `connectCoreAPI/src/WriteRefused.php`
- Modify: `connectCoreAPI/src/Db.php` (`write()` at line 63), `src/Http/Router.php` (`mount()` line 39, `dispatch()` line 69, the `guard()` call at line 146, `guard()` at line 176), `public/index.php` (line 37)
- Test: `bin/check-api-keys.php` Section A

**Interfaces:**
- Consumes: `ApiKeyStore`, `ApiKeyRepository` (Task 2).
- Produces:

```php
namespace Connect\Api;

final class WriteRefused extends \RuntimeException {}

// added to Db
public static function refuseWrites(string $reason): void;  // write() then throws WriteRefused($reason)
public static function allowWrites(): void;
public static function writesRefused(): bool;
```

```php
namespace Connect\Support;

final class ApiKey
{
    public const HEADER          = 'X-API-Key';
    public const LOGIN_PREFIX    = 'svc:';
    public const NEVER_GRANTABLE = ['manage_roles', 'manage_groups'];

    public static function useStore(?ApiKeyStore $store): void;  // null restores ApiKeyRepository
    /** Look the request's key up once. A value that is not 64 lowercase hex never reaches the store. */
    public static function resolve(Request $request): void;
    public static function active(): bool;      // a live key was resolved for this dispatch
    public static function name(): ?string;
    public static function login(): string;     // LOGIN_PREFIX . name
    /** A global permission key granted to this key. Always false for NEVER_GRANTABLE. */
    public static function holds(string $permKey): bool;
    public static function reset(): void;
}
```

```php
// Router
public function mount(string $mount, array $routes, ErrorRenderer $errors, bool $acceptsApiKeys = false): void;
```

- [ ] **Step 1: Implement `WriteRefused` and the three `Db` methods**

`Db::write()` throws `WriteRefused` before looking at its connection cache, so an already-open write connection is refused too.

- [ ] **Step 2: Implement `ApiKey`**

`resolve()` trims the header value, hashes it with `hash('sha256', …)` and asks the store. A store exception propagates.

- [ ] **Step 3: Change the router**

- `mount()` stores the flag on the group; `route()` passes it to `guard()`.
- `dispatch()` begins with `ApiKey::reset()` and `Db::allowWrites()`.
- `guard()` gains this block before its existing checks:

```php
if ($request->header(ApiKey::HEADER) !== null) {
    if (!$acceptsApiKeys) {
        return $errors->denied($request, 401, $permission);
    }

    ApiKey::resolve($request);

    if (!ApiKey::active()) {
        return JsonErrors::problem('unauthorized', 'The API key is not valid', ['reason' => 'invalid-api-key']);
    }

    if (!in_array($request->method, ['GET', 'HEAD'], true)) {
        return JsonErrors::problem('forbidden', 'This API key is read-only', [
            'reason'  => 'read-only-key',
            'allowed' => ['GET', 'HEAD'],
        ]);
    }

    Db::refuseWrites('A read-only API key is active on this request');

    if (Permissions::isSentinel($permission) || ApiKey::holds($permission)) {
        return null;
    }

    return JsonErrors::problem('forbidden', 'This API key lacks the permission this endpoint requires', [
        'reason'     => 'key-permission',
        'permission' => $permission,
    ]);
}
```

Update the `guard()` docblock: a key request never reaches the session checks below it.

- [ ] **Step 4: `public/index.php`**: pass `acceptsApiKeys: true` on the `/api/v1` mount only.

- [ ] **Step 5: Run the check**

Run: `$PHP bin/check-api-keys.php --check`
Expected: A1, A3–A14, A17 and A18 `ok`. A2, A5, A15 and A16 may still FAIL (they need Task 4).

- [ ] **Step 6: Commit**

```bash
git add src/Support/ApiKey.php connectCoreAPI/src/WriteRefused.php connectCoreAPI/src/Db.php src/Http/Router.php public/index.php
git commit -m "feat(api): X-API-Key path in the router guard, GET-only, write handle refused"
```

### Task 4: `CurrentUser` answers from the key

**Files:**
- Modify: `src/Support/CurrentUser.php` (`start()` line 68, `login()` line 83, `can()` line 161)
- Test: `bin/check-api-keys.php` cases A2, A5, A15, A16

**Interfaces:**
- Consumes: `ApiKey::active()`, `ApiKey::login()`, `ApiKey::holds()` (Task 3).

- [ ] **Step 1: Change three methods**

- `start()`: return at once when `ApiKey::active()`.
- `login()`: return `ApiKey::login()` when `ApiKey::active()`.
- `can()`: when `ApiKey::active()`, return `$andonType === null && $andonGroup === null && ApiKey::holds($permKey)`.

Add a paragraph to the class docblock: a request authenticated by an API key has no session at all; identity and permissions come from `ApiKey`.

- [ ] **Step 2: Run the check**

Run: `$PHP bin/check-api-keys.php --check`
Expected: every Section A and B line `ok`, exit 0.

- [ ] **Step 3: Commit**

```bash
git add src/Support/CurrentUser.php
git commit -m "feat(api): CurrentUser answers from an active API key without a session"
```

### Task 5: Every real write route refuses a key

**Files:**
- Modify: `bin/check-api-keys.php` (new Section C)

**Interfaces:**
- Consumes: the real `routes/api.php`; the fake store from Task 1.

- [ ] **Step 1: Add Section C**

Mount the real `routes/api.php` on a fresh `Router` at `/api/v1` with `acceptsApiKeys: true`. For every route whose method is not `GET`: replace each `{placeholder}` in its pattern with `1`, dispatch it with the valid test key (store grants: every enforced global key from `Permissions::withStatus(Permissions::ENFORCED)` except the sentinels, so a grant can never be what refused it), and assert 403 with `reason` = `read-only-key`. Report one summary line, `N write routes, all refused`, and one FAIL line per route that was not refused. Assert `N` equals the count of non-GET rows in the file and is greater than 100.

Then print, without dispatching, the GET routes grouped by permission: count of `@public`, count of `@authenticated`, and each named-permission GET route with its key. This is the list Task 7 uses to choose grants.

- [ ] **Step 2: Run the check**

Run: `$PHP bin/check-api-keys.php --check`
Expected: exit 0; the summary line reports 108 write routes unless `routes/api.php` has changed since 2026-11-13.

- [ ] **Step 3: Prove the sweep can fail**

Temporarily change the method list in `guard()` to `['GET', 'HEAD', 'POST']`, run the check, confirm Section C FAILs and exits 1, then restore the line and confirm exit 0. Do not commit the temporary change.

- [ ] **Step 4: Commit**

```bash
git add bin/check-api-keys.php
git commit -m "test(api): every write route in routes/api.php refuses an API key"
```

### Task 6: Minting script, GET audit, console note

**Files:**
- Create: `bin/issue-api-key.php`
- Modify: `views/pages/myIWT/api/core.php` (the rules list near line 148), `bin/check-api-keys.php` (new Section D)

**Interfaces:**
- Consumes: `ApiKeyRepository::issue()`, `::revoke()`, `ApiKey::NEVER_GRANTABLE`, `Permissions::scopeOf()`, `Permissions::statusOf()`.
- Produces:

```
$PHP bin/issue-api-key.php <name> [--grant=key1,key2]     prints the key on stdout, once
$PHP bin/issue-api-key.php <name> --revoke
Exit: 0 done · 1 unknown name on --revoke, or the database refused · 2 usage or an ungrantable key
```

and a pure function the script and the check share:

```php
namespace Connect\Support;
// in ApiKey
/** @return list<string> reasons the grant list is unacceptable; [] when it is fine */
public static function grantProblems(array $permKeys): array;
```

- [ ] **Step 1: Add Section D to the check script**

`ApiKey::grantProblems()` cases: `[]` → no problems; `['equipment_repair_edit', 'orders_quote_manage']` → no problems; `['manage_roles']` → one problem; `['manage_groups']` → one problem; `['@authenticated']` → one problem; `['no_such_key']` → one problem; a key whose `Permissions::statusOf()` is not `enforced` → one problem; a key whose `Permissions::scopeOf()` is not `global` → one problem.

- [ ] **Step 2: Run and confirm Section D fails**, then implement `ApiKey::grantProblems()` and confirm it passes.

- [ ] **Step 3: Write `bin/issue-api-key.php`**

Same conventions as `bin/issue-header-token.php`: `Cli::bootstrap`, `Cli::options($argv, ['grant', 'revoke'])`, the key (`bin2hex(random_bytes(32))`) is the only thing written to stdout, everything else to stderr, `Cli::log()` records the name and grants but never the key. `<name>` must match `^[a-z][a-z0-9-]{1,39}$`. Issuing an existing name replaces its key and grants at once. Usage text says so.

- [ ] **Step 4: Audit every GET route for side effects**

For each `GET` row in `routes/api.php`, read the handler method and what it calls. Flag any path that reaches `execute(`, `insert(`, `transaction(`, `selectWriting(`, `selectOneWriting(`, `attemptWrite(`, `Db::write()`, `NotificationService`, `CertInbox`, `RepairPictureStore`, `CurrentUser::grant`, `CurrentUser::revoke` or `Csrf::rotate`. With a key these already fail closed (`WriteRefused` → 500); the audit is so the bot's catalogue can leave them out. Append the result to this plan under a heading `## GET audit result`: either "none write" or one line per offender with file and line.

- [ ] **Step 5: Console note**

In `views/pages/myIWT/api/core.php`, add one list item after the `X-Device-Token` exception: an `X-API-Key` header authenticates a machine client for `GET` and `HEAD` only; any other method answers `403` with `reason: read-only-key`; no session or CSRF token is involved; keys are minted with `bin/issue-api-key.php`.

- [ ] **Step 6: Run everything**

Run: `$PHP bin/check-api-keys.php --check && $PHP -l bin/issue-api-key.php && $PHP -l bin/apply-api-keys.php && $PHP bin/audit-rbac.php --check`
Expected: exit 0 from each.

- [ ] **Step 7: Commit**

```bash
git add bin/issue-api-key.php src/Support/ApiKey.php views/pages/myIWT/api/core.php bin/check-api-keys.php
git commit -m "feat(api): bin/issue-api-key.php; API console note"
```

### Task 7: Deploy (each step that says OWNER waits for the owner's go-ahead)

**Files:**
- Modify (main tree, uncommitted): `e:\laragon\www\.claude\CLAUDE.md`, `e:\laragon\www\.claude\skills\database\SKILL.md`
- Modify: `e:\connectBot\.env`, `e:\connectCompute\.env` (one appended line each)

- [ ] **Step 1: Confirm the branch and the main tree's uncommitted files do not overlap**

```bash
cd /e/laragon/www
comm -12 <(git diff --name-only beta..core-api-key | sort) <(git status --porcelain | cut -c4- | sort)
```
Expected: no output.

- [ ] **Step 2: OWNER — create the table**

Run from the worktree: `$PHP bin/apply-api-keys.php`
Expected: `ok` for the `CREATE TABLE` and the `GRANT`, then the `connect_rw` grant line. Confirm `connect_ro` can read it: the grant listing for `connect_ro` covers `iwt_db.*` (if it is table-scoped, add `GRANT SELECT ON iwt_db.api_keys TO 'connect_ro'@'%'` to the SQL file, commit, and re-run).

- [ ] **Step 3: OWNER — merge**

```bash
cd /e/laragon/www
git merge --ff-only core-api-key
E:/laragon/bin/php/php-8.3.30-Win32-vs16-x64/php.exe bin/check-api-keys.php --check
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:9090/api/v1/health
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:9090/.env
```
Expected: fast-forward; check exit 0; `200`; `403`. The merge is the deploy: Apache serves this tree. Running the check here adds about 135 metering samples (mostly denied, two 5xx) under stub route names, so ConnectNet shows a short denied/error blip; that is the check, not traffic.

- [ ] **Step 4: Mint the two keys straight into the consumers' `.env` files**

```bash
cd /e/laragon/www
put_key() {   # put_key <env file> <name> [--grant=...]
    local env="$1" key; shift
    key="$($PHP bin/issue-api-key.php "$@")" || { echo "mint failed for $1" >&2; return 1; }
    [[ "$key" =~ ^[0-9a-f]{64}$ ]]           || { echo "mint for $1 printed something that is not a key" >&2; return 1; }
    { grep -v '^CORE_API_KEY=' "$env"; printf 'CORE_API_KEY=%s\n' "$key"; } > "$env.new" && mv "$env.new" "$env"
}
put_key /e/connectCompute/.env connectcompute
put_key /e/connectBot/.env     connectbot --grant=equipment_repair_edit,orders_quote_manage
```
The keys never reach the terminal. The mint's stdout is checked for the key's shape before anything is written (final review: a failed mint must not leave an empty or garbage line), and an existing `CORE_API_KEY` line is replaced, not duplicated. Afterwards confirm each file has exactly one `CORE_API_KEY=` line of 77 characters, by count and length only. Neither service reads `CORE_API_KEY` yet, so no restart is needed.

- [ ] **Step 5: Smoke test the served instance**

With `KEY` read from `/e/connectBot/.env` inside the command, never echoed:

| Request | Expect |
|---|---|
| `GET /api/v1/equipment/stock` with the key | 200, and no `Set-Cookie` response header |
| `GET /api/v1/equipment/parts` with the key | 200 |
| `GET /api/v1/platform/users` with the key | 403, `reason` `key-permission` |
| `POST /api/v1/equipment/labels/print` with the key | 403, `reason` `read-only-key` |
| `GET /api/v1/equipment/stock` with 64 `0`s as the key | 401, `reason` `invalid-api-key` |
| `GET /api/v1/equipment/stock` with no key | 401, no `reason` |
| `GET /api/v1/equipment/stock` with the `connectcompute` key | 200 |
| `GET /api/v1/equipment/parts` with the `connectcompute` key | 403, `reason` `key-permission` |
| `GET /` (a web page) with the key | 401, `reason` `api-key-not-accepted`, and no `Set-Cookie` response header |
| `GET /api/v1/equipment/stock` with the header spelled `x-api-key` | 200 (header-name case is Apache's to normalise; it cannot be tested in-process) |
| `GET /` with no key, as a browser would | 200, as before the merge |

Then the revoke path with a throwaway key: issue `smoke-check`, `GET /equipment/stock` → 200, `--revoke`, same request → 401.

- [ ] **Step 6: Docs, in the main tree, left uncommitted beside the owner's pending edits**

- `.claude/CLAUDE.md`, "Authorization and authentication": a paragraph stating that an `X-API-Key` on `/api/v1` authenticates a machine client for GET and HEAD only; the router refuses anything else and `Db::write()` throws while a key is active; keys live in `api_keys` as SHA-256 hashes and are minted, re-issued and revoked with `bin/issue-api-key.php`; `php bin/check-api-keys.php --check` proves every write route refuses one. Also extend the CSRF "one argued exception" sentence: a key request needs no exception because it can never be a write. And add to "Compute / API pipeline": the catalogued GETs are read by connectCompute and connectBot, so a response-shape change means updating their pins in the same change.
- `.claude/skills/database/SKILL.md`: in the section on driving requests from `curl`, a two-line example of a keyed GET.
- New skill `.claude/skills/core-api-consumers/SKILL.md` (owner request, 2026-11-13; write it with `superpowers:writing-skills`): use when a Core API route, response shape, permission or repository rule changed, to carry the change to connectCompute, connectFastAPI and connectBot. First version states only what is true at the end of phase 1: compute v2's ported SQL (`PORTS.toml`, `tools/drift.py`, `tools/parity.py`, compute's own `core-api-sync` skill), the two API keys and what each is granted, and that the bot does not read Core yet. Add one step to `.claude/skills/docs-sync/SKILL.md` that invokes it when the session touched `routes/api.php`, a controller's response or a repository rule, and one line for it in `.claude/CLAUDE.md`'s skill list. Phases 2, 4 and 5 extend it.

- [ ] **Step 7: Stop and report to the owner**: what is live, the check and smoke results, the GET audit result, and the named-permission GET list from Section C.

---

## Not in this plan

- Core reporting its git commit on `/health` (needed by Phase 4; planned there).
- Any change to connectBot or connectCompute code; they only receive a `.env` line.

## GET audit result

Run 2026-11-13 against branch `core-api-key` (73 GET routes in `routes/api.php`).

**None write.** No GET handler reaches `execute(`, `insert(`, `transaction(`, `selectWriting(`,
`selectOneWriting(`, `attemptWrite(`, `Db::write()`, `NotificationService`, `RepairPictureStore`,
`CurrentUser::grant`/`revoke` or `Csrf::rotate`, nor a file write (`file_put_contents`, `rename`,
`unlink`, `mkdir`, `fopen`, `copy`, `move_uploaded_file`).

How it was checked: a one-off call-graph walk built from PHP's tokenizer over `connectCoreAPI/src`
and `src`, following typed calls from each route's handler. The same tool, pointed at the 108 write
routes, finds a write on all 108, which is the evidence it can see one. It is static: it does not
follow closures or calls on untyped values (those were matched by method name instead and turned up
nothing more), so it is strong evidence, not proof. The server-side backstop is unchanged: with a
key, `Db::write()` throws.

Routes the walk flagged, each read by hand:

| Route | What it reaches | Verdict for the catalogue |
|---|---|---|
| `GET /orders/quotes/{id}` | `PartQuoteRepository::find()`, which can read on the write connection | False alarm: `QuoteService::detail()` calls `find($id)` with `$writing` false (`QuoteService.php:264`). Usable with a key. |
| `GET /search` | `CurrentUser::can()` for permission-gated result types | No write. With a key it answers from the key's grants. Usable. |
| `GET /me/drawer`, `GET /me/tickets/count` | `CurrentUser::login()`; reads recent items and ticket counts for that login | No write, but per-person: a key is `svc:<name>` and has none. Leave out. |
| `GET /livewire/usage`, `GET /livewire/demand` | An outbound HTTP GET to connectFastAPI v1 (`FastApiClient`) | No write. Already known: these still depend on v1. |
| `GET /livewire/certs/{id}/documents`, `…/documents/file`, `GET /livewire/cert-uploads`, `…/target`, `…/file` | `CertInbox` read methods (`list`, `resolve`, `filedDocuments`, `resolveFiled`) on the cert file share | No write. `…/file` returns file bytes; leave the two `file` routes out. |
