@echo off
rem Generates the synthetic clips used by the tests (PRD 10.2) into tests\media.
setlocal
cd /d "%~dp0.."
set FF=ffmpeg\ffmpeg.exe -v error -y
set OUT=tests\media
if not exist %OUT% mkdir %OUT%
set X264=-c:v libx264 -preset veryfast -crf 30 -pix_fmt yuv420p

%FF% -f lavfi -i smptehdbars=s=1920x1080:r=30:d=5 -f lavfi -i sine=f=440:r=48000:d=5 %X264% -c:a aac -shortest %OUT%\test_1080p_5s.mp4 || goto :fail
%FF% -f lavfi -i gradients=s=1280x720:r=25:d=3:seed=1 %X264% %OUT%\test_720p_3s_noaudio.mp4 || goto :fail
%FF% -f lavfi -i testsrc2=s=3840x2160:r=30:d=2 %X264% -crf 40 %OUT%\test_4k_2s.mp4 || goto :fail
%FF% -f lavfi -i testsrc2=s=640x360:r=30:d=4 -vf "select='not(mod(n,3))+gt(n,60)'" -fps_mode vfr %X264% %OUT%\test_vfr.mkv || goto :fail
%FF% -f lavfi -i sine=f=440:r=48000:d=10 -ac 2 %OUT%\test_tone.wav || goto :fail
%FF% -f lavfi -i "color=red@0.5:s=512x512,format=rgba" -frames:v 1 %OUT%\test_logo.png || goto :fail
%FF% -f lavfi -i testsrc2=s=640x360:r=30000/1001:d=3 %X264% "%OUT%\test_29.97.mp4" || goto :fail
%FF% -f lavfi -i testsrc2=s=640x360:r=30:d=2 -metadata:s:v rotate=0 %X264% %OUT%\rot.mp4 || goto :fail
%FF% -display_rotation 90 -i %OUT%\rot.mp4 -c copy %OUT%\test_rotated_phone.mp4 || goto :fail
del %OUT%\rot.mp4
rem A truncated copy: the index at the end of the file is missing.
powershell -NoProfile -Command "$b=[IO.File]::ReadAllBytes('%OUT%\test_1080p_5s.mp4'); [IO.File]::WriteAllBytes('%OUT%\test_corrupt.mp4', $b[0..([int]($b.Length/2))])" || goto :fail
echo Test media written to %OUT%
exit /b 0

:fail
echo Could not generate test media.
exit /b 1
