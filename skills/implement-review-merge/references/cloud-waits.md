# Wait in a cloud session

Bold names that this file does not define are those of `SKILL.md`.

1. Create a new directory for each target with `mktemp -d`.
2. Start the target as **Start** says, in one background call that also saves
   the time when its deadline passes and, when it ends, its exit status. Give
   the same deadline to the tool as its timeout:

   ```bash
   echo $(($(date +%s) + <deadline in seconds>)) > <dir>/deadline; <target>; echo $? > <dir>/exit
   ```

3. Wait in the foreground, with the Bash tool's `timeout` set to 600000:

   ```bash
   timeout 590 bash -c 'until [ -s <dir>/exit ] || [ "$(date +%s)" -ge "$(cat <dir>/deadline)" ]; do sleep 5; done'
   ```

   Run it again until it exits 0: the file exists, or the deadline passed.
   This is the only wait loop allowed.
4. When the file exists, read the target's output and take its exit status
   from the file, not from the notification. Then delete the directory.
5. When the deadline passed without the file, or the target ended without
   writing it, stop waiting and handle it as an expired deadline
   (**Background waits**). Then delete the directory.
