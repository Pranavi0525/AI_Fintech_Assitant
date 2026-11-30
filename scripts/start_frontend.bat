@echo off
cd /d "%~dp0\..\frontend"
if not exist node_modules call npm install
if not exist .env.local copy .env.local.example .env.local
call npm run dev
