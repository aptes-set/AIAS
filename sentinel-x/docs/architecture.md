# Sentinel-X Architecture

## 1. Project Architecture Overview

Sentinel-X adopts a layered backend architecture based on Spring Boot.

The system separates responsibilities through Controller, Service, Mapper, Entity and Utility layers, improving maintainability, scalability and security.

```
Client Request
      |
      v
Controller Layer
      |
      v
Service Layer
      |
      v
Mapper Layer
      |
      v
MySQL Database
```

---

## 2. Backend Module Structure

```
sentinel-x
│
├── controller
│   └── Handles HTTP requests and returns API responses
│
├── service
│   └── Implements core business logic
│
├── mapper
│   └── Database interaction layer
│
├── entity
│   └── Database entity mapping
│
├── dto
│   └── Data transfer objects between layers
│
├── config
│   └── Application and security configuration
│
├── filter
│   └── Request security filtering
│
├── utils
│   └── Common utility components
│
└── common
    └── Unified response and exception handling
```

---

## 3. Authentication Architecture

Sentinel-X uses JWT based authentication.

Authentication flow:

```
User Login
     |
     v
Controller receives credentials
     |
     v
Service verifies username/password
     |
     v
Generate Access Token + Refresh Token
     |
     v
Store Refresh Token
     |
     v
Return authentication result
```

---

## 4. Request Authentication Flow

For protected interfaces:

```
Client
  |
  | Authorization: Bearer Token
  |
  v
JwtAuthenticationFilter
  |
  v
Parse JWT Token
  |
  v
Validate Signature
  |
  v
Create Authentication Object
  |
  v
SecurityContext
  |
  v
Controller Access
```

---

## 5. Token Design

Sentinel-X uses a dual-token authentication mechanism.

### Access Token

Purpose:

* Access protected APIs
* Short lifetime
* Used for normal requests

### Refresh Token

Purpose:

* Obtain a new Access Token
* Stored on server side
* Supports token lifecycle management

Future improvements:

* Redis token blacklist
* Token rotation
* Multi-device login management
* Token revocation

---

## 6. Security Architecture Roadmap

Future security modules:

```
                 Sentinel-X

                      |
        +-------------+-------------+
        |                           |
 User Authentication          Security Engine
        |                           |
        |                           |
 JWT / RBAC                  Vulnerability Scanner
        |                           |
 Redis Token                 Python Security Tools
        |
 Audit Logs
```

---

## 7. Development Direction

Sentinel-X aims to become a comprehensive security platform integrating:

* Enterprise backend architecture
* Identity and access management
* Security automation
* Vulnerability analysis
* Security tool orchestration
* AI-assisted security research

This document will evolve together with the project architecture.
