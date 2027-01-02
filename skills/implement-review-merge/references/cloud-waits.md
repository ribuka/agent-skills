# Wait in a cloud session

Bold names that this file does not define are those of `SKILL.md`.

1. Create a new directory for each target with `mktemp -d`.
2. Start the target as **Start** says, with its exit status saved:
   `<target>; echo $? > <dir>/exit`.
3. Wait in the foreground, with the Bash tool's `timeout` set to 600000:
   `timeout 590 bash -c 'until [ -s <dir>/exit ]; do sleep 5; done'`.
   Run it again while the file is missing. This is the only wait loop allowed.
4. When the file exists, read the target's output and take its exit status
   from the file, not from the notification. Then delete the directory.
5. When the target's deadline passed, or it ended without writing the file,
   stop waiting and handle it as an expired deadline (**Background waits**).
