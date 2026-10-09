# Sentinel-X V2.0

<p align="center">
  A Security Operations Platform Based on Spring Boot
</p>

## 📌 Project Introduction

Sentinel-X is a security operations platform designed for cybersecurity research and engineering practice.

The project focuses on building an enterprise-level security platform with a clear architecture, scalable modules, and security-first design principles.

The current version implements the core backend foundation, including user management, authentication system, JWT token mechanism, database persistence, unified response handling, and global exception management.

Future versions will gradually integrate security scanning engines, vulnerability analysis, automated security workflows, and AI-assisted security analysis capabilities.

---

## 🛠 Technology Stack

### Backend

- Java 17
- Spring Boot 3.x
- Spring Security 6.x
- MyBatis-Plus
- MySQL 8.0

### Security

- JWT Authentication
- Access Token / Refresh Token mechanism
- BCrypt password encryption
- RBAC permission architecture (planned)

### Future Components

- Redis Token blacklist
- RabbitMQ task queue
- Python security scanning engine
- AI vulnerability analysis assistant
- Docker Compose deployment
- Prometheus + Grafana monitoring

---

## ✅ Current Features

### User System

- User registration
- User login
- Password encryption
- User information management

### Authentication

- JWT based authentication
- Access Token generation
- Refresh Token storage
- Security filter chain integration

### Backend Architecture

- Controller / Service / Mapper layered architecture
- DTO data transfer
- Entity mapping
- Global exception handling
- Unified API response format

---

## 📂 Project Structure
sentinel-x
├── controller # API interface layer
├── service # Business logic layer
├── mapper # Database access layer
├── entity # Database entity objects
├── dto # Data transfer objects
├── config # Security and application configuration
├── filter # Security filters
├── utils # Common utilities
└── common # Common response and exception handling

---

## 🚀 Development Roadmap

### Phase 1 - Backend Foundation

- [x] Spring Boot project initialization
- [x] Database integration
- [x] User registration/login
- [x] JWT authentication
- [x] Exception handling

### Phase 2 - Security Enhancement

- [ ] Access Token / Refresh Token optimization
- [ ] Redis Token blacklist
- [ ] Login device management
- [ ] Login audit logs
- [ ] RBAC permission system

### Phase 3 - Security Platform

- [ ] Vulnerability scanning engine
- [ ] Python security tools integration
- [ ] Task scheduling system
- [ ] AI vulnerability analysis assistant

---

## 🎯 Project Goal

The goal of Sentinel-X is to explore the engineering practices of modern security platforms and build a scalable system combining backend development, security research, and automated security capabilities.

---

## 📄 License

This project is currently under active development.