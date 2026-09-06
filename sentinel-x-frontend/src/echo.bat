@echo off
for /r %%a in (*.js) do     echo %%a >>result.txt 
for /r %%a in (*.ts) do     echo %%a >>result.txt 
for /r %%a in (*.vue) do     echo %%a >>result.txt 