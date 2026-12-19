[← Index](README.md)

# Connections and server errors

Four HTTP connections at most are open at the same time. Each server has its own
setting, from 1 to 32, shared by all its accounts, and `--threads` changes it for a
single command. In the window, the projects that are transferred together share it.

```shell
kobo-courier servers set eu --threads 8
kobo-courier servers set https://kf.example.org --threads 2
```

## When the server has problems

`download` and `upload` take care of it. Each time they stop, the report says why, and
the same command carries on from there (for `upload`, with `--target-asset-uid`).

| The server | What happens |
|---|---|
| is too busy (errors 502 and 504) | All the transfers with this server wait for 30 seconds, then use half as many connections. The pause doubles each time, up to 5 minutes, and the connections come back little by little. They stop after 5 pauses in a row without any answer |
| is too busy for a single submission | After 3 attempts, it is left out, and the report lists it |
| fails (error 500) | The submission is left out, and the report lists it. The transfer stops when it happens to 10 of the last 100 submissions. A submission that the server was too busy for counts too |
| blocks whoever sends too many requests (error 503, or 400 with a web page) | The transfer stops at once. Wait a few minutes, and use fewer connections |

---

← Previous: [Uploading submissions](transfer.md) | [Index](README.md) | Next: [Files](files.md) →
