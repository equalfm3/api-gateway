# API Gateway

A production-grade API gateway built from first principles: token bucket and sliding window rate limiting to protect backend services, circuit breaker pattern to prevent cascade failures, dynamic request routing with path matching and load balancing, JWT authentication with role-based access control, and request/response transformation pipelines. Demonstrates the core architecture behind Kong, Envoy, and AWS API Gateway — and why a well-designed gateway is the front door that determines whether a distributed system is reliable or fragile.

## Theory & Background

### Why API Gateways?

In a microservices architecture, clients don't talk directly to individual services — they talk to a **gateway** that sits in front of everything. Without a gateway, every client needs to know the address of every service, handle authentication independently, implement its own retry logic, and deal with service failures. This creates tight coupling, duplicated logic, and a fragile system.

The gateway is a **reverse proxy with intelligence**. It accepts all incoming requests, authenticates the caller, applies rate limits, routes the request to the correct backend service, and transforms the response before returning it. If a backend service is failing, the gateway's circuit breaker stops sending it traffic before the failure cascades. If a client is sending too many requests, the rate limiter throttles them before they overwhelm the backend.

The key insight is **separation of concerns**: cross-cutting concerns (auth, rate limiting, logging, transformation) are handled once at the gateway, not reimplemented in every service. This makes individual services simpler and the system as a whole more consistent.

### Architecture Overview

The gateway processes each request through a **middleware pipeline**: authentication, rate limiting, routing, circuit breaking, request transformation, backend forwarding, response transformation, and logging. Each middleware can short-circuit the pipeline (e.g., rate limiter returns 429, auth returns 401) or pass the request to the next stage.

```mermaid
flowchart LR
    Client["Client"]
    
    subgraph Gateway
        Auth["JWT Auth"]
        RL["Rate Limiter"]
        Router["Router"]
        CB["Circuit Breaker"]
        ReqT["Request Transform"]
        Proxy["Reverse Proxy"]
        ResT["Response Transform"]
    end

    subgraph Backend Services
        S1["User Service"]
        S2["Order Service"]
        S3["Payment Service"]
    end

    Client --> Auth
    Auth --> RL
    RL --> Router
    Router --> CB
    CB --> ReqT
    ReqT --> Proxy
    Proxy --> S1
    Proxy --> S2
    Proxy --> S3
    S1 --> ResT
    S2 --> ResT
    S3 --> ResT
    ResT --> Client

    style Auth fill:#e74c3c,color:#fff
    style RL fill:#3498db,color:#fff
    style Router fill:#2ecc71,color:#fff
    style CB fill:#f39c12,color:#fff
```

### Rate Limiting

Rate limiting protects backend services from being overwhelmed by too many requests. The gateway implements two complementary algorithms:

**Token Bucket** is the most common rate limiting algorithm. Imagine a bucket that holds $B$ tokens. Tokens are added at a constant rate $r$ (tokens per second). Each request consumes one token. If the bucket is empty, the request is rejected.

```math
\text{tokens}(t) = \min\left(B, \text{tokens}(t_{\text{prev}}) + r \cdot (t - t_{\text{prev}})\right)
```

```math
\text{allow}(t) = \begin{cases} \text{true, tokens}(t) \leftarrow \text{tokens}(t) - 1 & \text{if tokens}(t) \geq 1 \\ \text{false} & \text{otherwise} \end{cases}
```

The token bucket allows **bursts** up to $B$ requests (the bucket capacity) while enforcing a long-term average rate of $r$ requests per second. This is ideal for APIs where occasional bursts are acceptable but sustained overload is not.

**Sliding Window** provides a smoother rate limit without the burstiness of token buckets. It counts requests in a sliding time window of duration $W$:

```math
\text{count}(t) = |\{r \in \text{requests} : t - W < \text{time}(r) \leq t\}|
```

```math
\text{allow}(t) = \text{count}(t) < L
```

where $L$ is the maximum number of requests allowed in the window. The sliding window is implemented efficiently using a **sorted set** of timestamps — on each request, expired timestamps are removed and the current count is checked.

A practical optimization is the **sliding window counter**, which approximates the sliding window using two fixed windows:

```math
\text{count}_{\text{approx}}(t) = \text{count}_{\text{prev}} \cdot (1 - f) + \text{count}_{\text{curr}}
```

where $f$ is the fraction of the current window that has elapsed. This requires only two counters instead of storing every timestamp.

### Circuit Breaker

The circuit breaker prevents a failing backend service from taking down the entire system. Without it, requests to a failing service pile up, consuming threads and connections, eventually causing the gateway itself to become unresponsive — a **cascade failure**.

The circuit breaker is a state machine with three states:

```mermaid
stateDiagram-v2
    [*] --> Closed: Initial state (traffic flows)

    Closed --> Open: Failure rate exceeds threshold
    Closed --> Closed: Request succeeds

    Open --> HalfOpen: Timeout expires (probe)
    Open --> Open: Requests rejected immediately

    HalfOpen --> Closed: Probe request succeeds
    HalfOpen --> Open: Probe request fails

    note right of Closed: Monitoring failures<br/>Threshold: 50% in 10s window
    note right of Open: All requests fail fast<br/>Timeout: 30 seconds
    note right of HalfOpen: Allow one probe request<br/>to test recovery
```

**Closed** (normal operation): Requests flow through. The breaker monitors the failure rate over a sliding window. If the failure rate exceeds a threshold $\tau$ (e.g., 50% of requests fail within 10 seconds), the breaker **trips** to Open.

```math
\text{failure\_rate} = \frac{\text{failures}}{\text{total}} \quad \text{trip if } \text{failure\_rate} > \tau \text{ and total} > n_{\text{min}}
```

The minimum request count $n_{\text{min}}$ prevents the breaker from tripping on a single failed request.

**Open** (failing fast): All requests are immediately rejected with a 503 Service Unavailable, without contacting the backend. This gives the failing service time to recover. After a timeout $T_{\text{open}}$ (e.g., 30 seconds), the breaker transitions to Half-Open.

**Half-Open** (probing): The breaker allows a single probe request through. If it succeeds, the breaker resets to Closed. If it fails, the breaker returns to Open and resets the timeout.

### Request Routing

The router maps incoming requests to backend services based on URL path, HTTP method, headers, and query parameters. Routes are defined declaratively:

```
/api/v1/users/*     → user-service:8080
/api/v1/orders/*    → order-service:8081
/api/v1/payments/*  → payment-service:8082
```

The router uses a **trie (prefix tree)** for efficient path matching. Each node in the trie represents a path segment, and leaf nodes contain the routing configuration. Wildcard segments (`*`) and parameterized segments (`:id`) are supported.

Path matching complexity is $O(k)$ where $k$ is the number of segments in the request path, regardless of the number of routes — compared to $O(n \cdot k)$ for linear scanning of $n$ routes.

**Load balancing** distributes requests across multiple instances of a backend service:

- **Round-robin**: Requests are distributed evenly in order. Simple and fair, but doesn't account for instance health or load.
- **Weighted round-robin**: Instances with higher weights receive proportionally more traffic. Useful when instances have different capacities.
- **Least connections**: Requests go to the instance with the fewest active connections. Adapts to varying request durations.

```math
\text{next\_instance}_{\text{weighted}}(t) = \arg\max_i \left(\frac{w_i}{\sum_j w_j} - \frac{\text{requests}_i(t)}{\sum_j \text{requests}_j(t)}\right)
```

```mermaid
sequenceDiagram
    participant C as Client
    participant G as Gateway
    participant RL as Rate Limiter
    participant CB as Circuit Breaker
    participant S1 as Service Instance 1
    participant S2 as Service Instance 2

    C->>G: GET /api/v1/users/42
    G->>G: JWT verify → valid, role=admin
    G->>RL: Check rate limit (client_id)
    RL-->>G: Allowed (45/100 tokens remaining)

    G->>G: Route match: /api/v1/users/* → user-service
    G->>CB: Check circuit state (user-service)
    CB-->>G: Closed (healthy)

    G->>G: Load balance (round-robin)
    G->>S1: Forward GET /users/42
    S1-->>G: 200 OK {user data}

    G->>G: Transform response (add headers, filter fields)
    G-->>C: 200 OK {transformed user data}

    Note over C,S2: Later: Service Instance 1 starts failing

    C->>G: GET /api/v1/users/43
    G->>CB: Check circuit state
    CB-->>G: Open (tripped 5s ago)
    G-->>C: 503 Service Unavailable (circuit open)
```

### JWT Authentication

The gateway authenticates every request using **JSON Web Tokens** (JWT). The client includes a token in the `Authorization` header, and the gateway verifies it without contacting an external auth service — the verification is purely cryptographic.

A JWT consists of three parts: header (algorithm and token type), payload (claims — user ID, roles, expiration), and signature. The gateway verifies the signature using the issuer's public key:

```math
\text{valid} = \text{verify}(\text{header} \| \text{payload}, \text{signature}, \text{public\_key})
```

After verification, the gateway checks claims:
- **Expiration** ($\text{exp}$): Token must not be expired ($t_{\text{now}} < \text{exp}$)
- **Issuer** ($\text{iss}$): Token must be from a trusted issuer
- **Audience** ($\text{aud}$): Token must be intended for this gateway
- **Roles/scopes**: The user must have the required role for the requested endpoint

Role-based access control (RBAC) maps roles to permissions:

```math
\text{authorized}(u, e) = \text{role}(u) \in \text{required\_roles}(e)
```

### Request/Response Transformation

The gateway can modify requests before forwarding and responses before returning. Common transformations:

- **Header injection**: Add tracing headers (`X-Request-ID`, `X-Correlation-ID`), authentication context, or routing metadata
- **Path rewriting**: Strip the API version prefix (`/api/v1/users/42` → `/users/42`)
- **Body transformation**: Convert between formats (XML ↔ JSON), filter sensitive fields, add pagination metadata
- **Response aggregation**: Combine responses from multiple backend services into a single response

```mermaid
gantt
    title Request Processing Pipeline (per request)
    dateFormat X
    axisFormat %s ms

    section Middleware
        JWT verification       :0, 2
        Rate limit check       :2, 3
        Route matching         :3, 4
        Circuit breaker check  :4, 5
        Request transform      :5, 6

    section Backend
        Network round-trip     :6, 20
        Service processing     :20, 45

    section Response
        Response transform     :45, 47
        Logging and metrics    :47, 48
```

### Tradeoffs and Alternatives

| Aspect | This Implementation | Alternative | Tradeoff |
|--------|-------------------|-------------|----------|
| **Rate limiting** | Token bucket + sliding window | Fixed window, leaky bucket, distributed rate limiting (Redis) | Token bucket allows bursts; fixed window has boundary issues; leaky bucket enforces strict rate; distributed rate limiting is needed for multi-instance gateways but adds latency |
| **Circuit breaker** | Failure-rate based with half-open probe | Timeout-based, error-count based, adaptive (ML-based) | Failure-rate is robust to low traffic; error-count trips too easily at low volume; timeout-based is simpler but less precise; adaptive learns optimal thresholds but is complex |
| **Routing** | Trie-based path matching | Regex matching, hash-based, service mesh (sidecar proxy) | Trie is fast ($O(k)$) and supports wildcards; regex is flexible but slow ($O(n)$ routes); hash-based is $O(1)$ but doesn't support patterns; service mesh moves routing to sidecars, eliminating the central gateway |
| **Auth** | JWT with local verification | OAuth2 token introspection, mTLS, API keys | JWT is fast (no network call) but can't be revoked until expiry; introspection supports revocation but adds latency; mTLS provides mutual auth but is complex to manage; API keys are simple but less secure |
| **Load balancing** | Round-robin and least connections | Consistent hashing, random, power of two choices | Round-robin is simple and fair; least connections adapts to load; consistent hashing provides session affinity; power of two choices balances simplicity and load awareness |

### Key References

- Nygard, "Release It!" (2018), Chapter 5: Stability Patterns — [Pragmatic Bookshelf](https://pragprog.com/titles/mnee2/release-it-second-edition/)
- Fowler, "Circuit Breaker" — [martinfowler.com](https://martinfowler.com/bliki/CircuitBreaker.html)
- RFC 6585, "Additional HTTP Status Codes" (429 Too Many Requests) — [IETF](https://datatracker.ietf.org/doc/html/rfc6585)
- RFC 7519, "JSON Web Token (JWT)" — [IETF](https://datatracker.ietf.org/doc/html/rfc7519)
- Li et al., "Rate Limiting at Scale" — [Cloudflare Blog](https://blog.cloudflare.com/counting-things-a-lot-of-different-things/)

## Real-World Applications

An API gateway is the single entry point for all client traffic in a microservices architecture. It handles the cross-cutting concerns that every service needs — authentication, rate limiting, routing, and resilience — so that individual services can focus on business logic. Without a gateway, these concerns are duplicated across every service, creating inconsistency and operational burden.

| Industry | Use Case | Impact |
|----------|----------|--------|
| **Microservices platforms** | Central entry point for hundreds of backend services, handling authentication, rate limiting, and routing for all internal and external API traffic | Reduces per-service boilerplate by 40-60%; circuit breakers prevent cascade failures that would otherwise take down entire platforms during partial outages |
| **SaaS platforms** | Multi-tenant API management with per-customer rate limits, usage metering, and tiered access control based on subscription plans | Enables usage-based pricing models; rate limiting prevents any single tenant from degrading service for others (noisy neighbor problem) |
| **Mobile backends** | API gateway optimized for mobile clients: response compression, field filtering (return only requested fields), and request batching to reduce round trips | Reduces mobile data usage by 30-50% through response transformation; batching cuts the number of network round trips, improving app responsiveness on slow connections |
| **Partner APIs** | External API exposure with API key management, request throttling, and detailed usage analytics for billing and capacity planning | Provides granular control over third-party access; usage analytics enable accurate partner billing and capacity forecasting |
| **Multi-tenant systems** | Tenant-aware routing that directs requests to tenant-specific backend instances or shared instances with tenant isolation | Enables both dedicated and shared deployment models from a single gateway configuration; JWT claims carry tenant context through the entire request pipeline |

## Project Structure

```
api-gateway/
├── src/
│   ├── __init__.py
│   ├── ratelimit/
│   │   ├── __init__.py
│   │   ├── token_bucket.py        # Token bucket algorithm: burst capacity + sustained rate
│   │   ├── sliding_window.py      # Sliding window counter: smooth rate limiting
│   │   └── limiter.py             # Rate limiter facade: per-client, per-route, global limits
│   ├── circuit_breaker/
│   │   ├── __init__.py
│   │   ├── breaker.py             # Circuit breaker state machine: closed, open, half-open
│   │   ├── metrics.py             # Failure rate tracking: sliding window of success/failure counts
│   │   └── registry.py            # Per-service circuit breaker registry and configuration
│   ├── routing/
│   │   ├── __init__.py
│   │   ├── trie.py                # Trie-based path matching with wildcards and parameters
│   │   ├── router.py              # Request routing: path + method → backend service
│   │   └── load_balancer.py       # Load balancing: round-robin, weighted, least connections
│   └── auth/
│       ├── __init__.py
│       ├── jwt_auth.py            # JWT verification: signature check, claims validation, expiry
│       ├── rbac.py                # Role-based access control: role → permission mapping
│       └── middleware.py          # Auth middleware: extract token, verify, inject user context
├── requirements.txt
├── .gitignore
└── README.md
```

## Quick Start

```bash
pip install -r requirements.txt

# Start the gateway with a sample route configuration
python -m src.routing.router --config examples/routes.yaml --port 8080

# Test rate limiting with token bucket (100 req/s, burst of 20)
python -m src.ratelimit.token_bucket --rate 100 --burst 20 --simulate 200

# Test sliding window rate limiting
python -m src.ratelimit.sliding_window --window 60 --limit 1000 --simulate 1500

# Demonstrate circuit breaker behavior under failure
python -m src.circuit_breaker.breaker --failure-rate 0.6 --threshold 0.5 --timeout 30

# Verify JWT tokens and check RBAC permissions
python -m src.auth.jwt_auth --token examples/sample.jwt --required-role admin
```

## Implementation Details

### What makes this non-trivial

- **Token bucket with atomic operations**: The token bucket must handle concurrent requests correctly — two requests arriving simultaneously should each consume one token, not both read the same token count and both succeed. The implementation uses compare-and-swap semantics on the token count, with a fallback to mutex locking for environments without CAS support.
- **Sliding window with memory-efficient storage**: Storing every request timestamp for sliding window rate limiting consumes unbounded memory under high traffic. The implementation uses the sliding window counter approximation (two fixed windows with weighted interpolation), which requires only $O(1)$ space per client while providing accuracy within 0.01% of the exact sliding window.
- **Circuit breaker with configurable failure classification**: Not all errors should trip the circuit breaker — a 404 Not Found is a client error, not a backend failure. The implementation allows configuring which HTTP status codes and exception types count as failures, and supports per-route circuit breaker configurations with different thresholds and timeouts.
- **Trie-based router with parameterized paths**: The routing trie supports static segments (`/users`), parameterized segments (`/:id`), and wildcard segments (`/*`). When multiple routes match (e.g., `/users/admin` matches both `/users/:id` and `/users/admin`), the router uses a priority system: static > parameterized > wildcard. The implementation handles route conflicts at registration time rather than at request time.
- **JWT verification with key rotation**: The gateway supports multiple signing keys (identified by the `kid` header claim) and can fetch new keys from a JWKS endpoint when an unknown `kid` is encountered. This enables zero-downtime key rotation — the auth service can start signing with a new key before the old key expires, and the gateway will automatically discover and cache the new key.
