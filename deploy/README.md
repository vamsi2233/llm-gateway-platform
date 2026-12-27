# Put the platform on a server

The live site is one server that runs the same `docker-compose.yml` as your computer. `live.yml` adds what a public site needs: HTTPS, a restart after a reboot, and small log files.

You need a server with Ubuntu, 2 CPUs and at least 2 GB of memory, and a domain name that points to its IP address. The live site uses an AWS c7i-flex.large with 4 GB. Ports 80 and 443 must be open to everyone. At AWS, the user is called `ubuntu`, as in the commands below.

1. On the server, install Docker and get the code. Then log out and in again, so that you may use Docker without `sudo`:

```
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
git clone https://github.com/vamsi2233/llm-gateway-platform.git
exit
```

   With only 2 GB of memory, also add 2 GB of swap, so that the build does not run out of memory:

```
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

2. On your computer, in the project folder, copy your `.env` with the provider keys to the server:

```
scp -i <key file> .env ubuntu@<server IP>:llm-gateway-platform/.env
```

3. On the server, add the live settings and start everything:

```
cd llm-gateway-platform
sh deploy/live_env.sh <domain name>
docker compose up -d --build
```

The script creates new passwords for the database and the dashboard, and new keys for the refund agent and the eval runner. It prints the dashboard password.

| Later, to | Run on the server |
| --- | --- |
| Update the site | `git pull && docker compose up -d --build` |
| See what is running | `docker compose ps -a` |
| Read the logs | `docker compose logs gateway --tail 50` |

Only ports 80 and 443 are public. Postgres, Redis and the services listen on the server itself only.

## Load test

This starts a second, temporary copy of the gateway on the same server, with its own database and the fake provider. It has no public address, uses none of the real providers' limits, and leaves the live site and its data alone. The copy shares the server's CPUs with the live site, so the times are realistic.

```
docker compose -p loadtest -f docker-compose.yml -f deploy/load-test.yml run --build --rm load-test
docker compose -p loadtest -f docker-compose.yml -f deploy/load-test.yml down -v
```

The first command takes about three minutes after the build. The second one removes the copy and its test data. `-p loadtest` is what keeps it apart from the live site, so do not leave it out.

| Load | What it does |
| --- | --- |
| `steady` | 50 people read a streamed answer and then ask the next question, for 20 seconds |
| `bursts` | The worst case: 50 questions in the same instant, five times |

"Added" is the gateway's own time from the traces, without the waiting for the provider and the client.
