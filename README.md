# GoGuardian Emulator (Built for my district fusd)

this somehow works. This is also built for only my district, for others, you would need to change the license key and maybe other stuff.

## Configing
1. rename config.json.example to config.json
2. in the name and email field enter your name and school email
3. for the profile id, its a bit complicated, get on a windows pc with admin access, get something like http debugger pro, load into your school chrome profile, wait for the goguardian extention to load. then intercept one of the auth http requests and grab the profile id. or just tell your ai to do it
4. dont touch anything else and save the file.

## Running 
because i didn't include a requirements, manually go through emu.py and install all the packages you dont have, or just run it and install whatever errors. Once you have all the packages, run emu.py and just wait. there is a console built in, run help to find all commands

## Exploit
The main exploit being launched is the flood, you can run "flood 100" to flood 100 students / mini tiles on the teachers screen.

## AI Usage
65 percent of this entire project was made using artex and glm 5.3 ablitterated from refuseless. the only thing it struggled with was mainly the actual reversing of goguardian and runtime analysis / http debugging. it also didn't think of using webcrack but thats outside of scope maybe? API docs are also generated so take those with a grain of salt

# ALSO
remember to always run on school's ip range in order to capture livemode sessions.
