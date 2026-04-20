# AWS Deployment Guide — FastAPI on ECS Fargate

A complete reference for deploying a containerized FastAPI application on AWS. Everything documented here was built hands-on and explains not just the "how" but the "why" behind each decision.

---

## Table of Contents

1. [Architecture Overview](#architecture-overview)
2. [IAM — Identity and Access Management](#iam)
3. [VPC — Virtual Private Cloud](#vpc)
4. [Security Groups](#security-groups)
5. [EC2 — Elastic Compute Cloud](#ec2)
6. [RDS — Relational Database Service](#rds)
7. [ECR — Elastic Container Registry](#ecr)
8. [ECS — Elastic Container Service](#ecs)
9. [ALB — Application Load Balancer](#alb)
10. [ACM — AWS Certificate Manager](#acm)
11. [Secrets Manager](#secrets-manager)
12. [S3 — Simple Storage Service](#s3)
13. [SQS — Simple Queue Service](#sqs)
14. [SES — Simple Email Service](#ses)
15. [ElastiCache — Redis](#elasticache)
16. [CloudWatch — Monitoring and Logging](#cloudwatch)
17. [CI/CD — GitHub Actions](#cicd)
18. [How Everything Connects](#how-everything-connects)
19. [Deployment Checklist](#deployment-checklist)
20. [Common Problems and Solutions](#common-problems-and-solutions)
21. [Lambda — Serverless Worker](#lambda)

---

## Architecture Overview

Before diving into individual services, here is the full picture of what was built and how traffic flows through it:

```
Internet
    │
    ▼
┌─────────────────────────────────────────────────────────┐
│  ALB (Application Load Balancer)                        │
│  - Public subnets (eu-west-1a, eu-west-1b)             │
│  - Listens on port 80 (HTTP) and 443 (HTTPS)           │
│  - SSL certificate from ACM                             │
│  - Forwards traffic to ECS containers on port 8000      │
└─────────────────────────────────────────────────────────┘
    │
    ▼ (internal VPC routing)
┌─────────────────────────────────────────────────────────┐
│  ECS Fargate Task (FastAPI container)                   │
│  - Public subnet (has internet access for ECR/CW)       │
│  - Port 8000                                            │
│  - Pulls image from ECR                                 │
│  - Reads secrets from Secrets Manager                   │
│  - Writes logs to CloudWatch                            │
└─────────────────────────────────────────────────────────┘
    │
    ▼ (internal VPC routing, port 5432)
┌─────────────────────────────────────────────────────────┐
│  RDS PostgreSQL                                         │
│  - Private subnet (no internet access)                  │
│  - Only accepts connections from ECS security group     │
└─────────────────────────────────────────────────────────┘
```

### Request flow step by step

1. User visits `https://api.expence-tracker.club/health`
2. DNS resolves to the ALB's IP address (via CNAME record)
3. ALB receives the request on port 443, terminates SSL
4. ALB checks the target group — finds healthy ECS container
5. ALB forwards the request to the container on port 8000
6. FastAPI processes the request, queries RDS if needed
7. Response goes back through ALB to the user

---

## IAM

### What is IAM?

IAM (Identity and Access Management) is AWS's permission system. It controls **who can do what** in your AWS account. Every single action in AWS — creating a server, reading a secret, pushing a Docker image — goes through IAM.

There are three core concepts:

- **Users** — real people or machines that need AWS access
- **Groups** — collections of users that share the same permissions
- **Roles** — temporary identities assumed by AWS services (not humans)
- **Policies** — JSON documents that define what is allowed or denied

### The root account problem

When you first create an AWS account, you have a root user. Root has unlimited power — it can delete your entire account, close billing, do anything. If root credentials leak, everything is gone with no recourse.

**Root should never be used for daily work.** The only things root should ever do:
- Enable MFA on root itself (first thing you do)
- Billing and account-level settings
- Recovery scenarios

### Users and console access

When you create an IAM user, you choose whether they can:
- Log into the AWS Console (web UI) — needs a password
- Use the AWS CLI/API — needs access keys (Key ID + Secret)
- Both

For developers, both are typically needed. Console access lets them browse services and view logs. CLI access lets them run `aws` commands and interact with services programmatically.

**Always enforce MFA** on any user with console access. Without MFA, a leaked password = full account access.

### Groups

Groups exist so you don't attach policies to individual users. Instead:

1. Create a group (e.g., `Developers`)
2. Attach policies to the group
3. Add users to the group

When a developer's role changes, you move them between groups — you never need to touch individual policy attachments.

**Groups created in this project:**

| Group | Policy | Purpose |
|---|---|---|
| `Admins` | `AdministratorAccess` | Full AWS access |
| `Developers` | Custom scoped policy | Deploy and debug, no destructive actions |

### Developer policy — what to include

A good developer policy gives access to the services they actually use:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "ecs:*",
        "ecr:*",
        "logs:*",
        "s3:GetObject",
        "s3:PutObject",
        "rds:Describe*",
        "secretsmanager:GetSecretValue"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Deny",
      "Action": [
        "rds:DeleteDBInstance",
        "rds:DeleteDBCluster",
        "s3:DeleteBucket",
        "ecs:DeleteCluster",
        "iam:*",
        "organizations:*"
      ],
      "Resource": "*"
    }
  ]
}
```

The `Deny` block is important — explicit denies always override allows. This prevents developers from accidentally deleting production infrastructure even if a broader policy allows it.

### Roles — for AWS services

Roles are not for humans. They are identities that AWS services assume to interact with other AWS services. The key difference from users: roles use **temporary credentials** that expire automatically.

**You never create access keys for roles.** AWS handles credential rotation automatically.

**Roles created in this project:**

**`ecsTaskExecutionRole`** — Used by the ECS agent (not your code) to:
- Pull your Docker image from ECR
- Write logs to CloudWatch
- Read secrets from Secrets Manager

**`ECSTaskRole`** (optional) — Used by your application code to:
- Access S3 buckets
- Call other AWS services from within your container

The distinction matters: `executionRole` is for ECS infrastructure tasks, `taskRole` is for your application's business logic.

### Service-linked roles

Some AWS services create their own IAM roles automatically. `AWSServiceRoleForECS` is one — ECS creates it when you first use the service. You can't delete or modify these roles; AWS manages them.

### Principle of least privilege

The most important IAM concept: give the minimum permissions needed to do the job. Never start with `AdministratorAccess` and work backwards — that never actually happens. Start minimal and add permissions when something breaks.

For production: developers get full access to dev/staging environments but read-only to production. Enforce this with resource tags:

```json
{
  "Effect": "Deny",
  "Action": ["ecs:UpdateService", "rds:*"],
  "Resource": "*",
  "Condition": {
    "StringEquals": {
      "aws:ResourceTag/Environment": "prod"
    }
  }
}
```

---

## VPC

### What is a VPC?

VPC (Virtual Private Cloud) is your own private section of AWS's network. Think of AWS as a massive data center shared by millions of customers. A VPC is your company's private floor in that building — isolated from everyone else, with walls you control.

Without a VPC, all your services would be in a shared public space. With a VPC, you define:
- Your own IP address range
- Which resources are publicly accessible
- Which resources are completely private
- How traffic flows between services

Every resource you create in AWS lives inside a VPC. Even if you don't explicitly create one, AWS puts resources in your account's "default VPC."

### CIDR blocks

When you create a VPC, you define an IP address range using CIDR notation. For this project: `10.0.0.0/16`

This means:
- All IPs from `10.0.0.0` to `10.0.255.255` belong to your VPC
- That's 65,536 possible IP addresses
- `/16` means the first 16 bits are fixed, the rest are yours to assign

You then divide this range into subnets — smaller chunks of the address space assigned to specific availability zones.

### Subnets

A subnet is a subdivision of your VPC's IP range, tied to a specific Availability Zone (AZ). AZs are physically separate data centers within the same AWS region — they have independent power, cooling, and networking.

**Why multiple AZs?** If one data center goes down, your app stays up because resources in other AZs continue running.

**Subnet types:**

**Public subnet** — has a route to the Internet Gateway. Resources in public subnets CAN have public IP addresses and receive inbound traffic from the internet.

**Private subnet** — has NO route to the Internet Gateway. Resources here are completely isolated from the public internet. They cannot be reached from outside, and they cannot initiate outbound connections to the internet (without a NAT Gateway or VPC Endpoint).

**Subnets created in this project:**

```
VPC: taskmanager (10.0.0.0/16)
├── Public Subnet A  (eu-west-1a)  — ALB node
├── Public Subnet B  (eu-west-1b)  — ALB node
├── Private Subnet A (eu-west-1a)  — RDS (ECS currently in public)
└── Private Subnet B (eu-west-1b)  — RDS
```

### Internet Gateway

The Internet Gateway (IGW) is what connects your VPC to the internet. It's a managed AWS component — you just attach it to your VPC and update route tables.

Without an IGW, nothing in your VPC can communicate with the internet, even if it has a public IP.

### Route Tables

Route tables control where network traffic goes. Each subnet is associated with a route table that tells traffic where to go based on destination IP.

**Public subnet route table:**
```
Destination     Target
10.0.0.0/16     local          ← traffic within VPC stays local
0.0.0.0/0       igw-xxxxx      ← everything else goes to internet
```

**Private subnet route table:**
```
Destination     Target
10.0.0.0/16     local          ← traffic within VPC stays local
(no 0.0.0.0/0 entry)           ← no internet access
```

The `0.0.0.0/0` entry is the key difference. Public subnets have it pointing to the IGW; private subnets don't have it at all.

### NAT Gateway

A NAT Gateway allows resources in **private** subnets to initiate outbound connections to the internet, while preventing inbound connections from the internet.

Use case: your ECS container in a private subnet needs to call an external API or pull a package. With NAT Gateway, it can initiate that connection. But no one from the internet can initiate a connection TO your container.

**Cost:** ~$32/month + data transfer fees. This is why this project currently runs ECS in a public subnet — to avoid NAT Gateway costs while learning.

**For production:** ECS should be in private subnets with either NAT Gateway or VPC Endpoints.

### VPC Endpoints

VPC Endpoints create a direct private connection between your VPC and AWS services, bypassing the internet entirely.

Without endpoints, a resource in a private subnet trying to reach ECR or Secrets Manager would need to go out to the internet (via NAT Gateway) and come back in to AWS's public endpoints.

With VPC Endpoints, traffic stays entirely within AWS's internal network.

**Two types:**

**Interface Endpoint** — creates an Elastic Network Interface (ENI) with a private IP in your subnet. Used for most AWS services (ECR, Secrets Manager, SSM, CloudWatch). Costs ~$7/month per endpoint.

**Gateway Endpoint** — adds a route to your route table. Free. Only works for S3 and DynamoDB.

**Endpoints needed for ECS in private subnets:**
```
ecr.api           — ECR API calls
ecr.dkr           — Docker image pulls from ECR
secretsmanager    — read secrets
logs              — CloudWatch Logs
ssm               — Systems Manager (for SSH-less access)
s3                — S3 (Gateway, free)
```

### Connecting to private resources locally

Since private subnets block inbound internet connections, you need a bridge to connect from your laptop:

**Option 1 — Bastion Host:**
A small EC2 instance in a public subnet. You SSH into it, then it forwards your connection to private resources. The Bastion is your controlled entry point into the VPC.

```
Laptop → SSH → Bastion (public subnet) → RDS (private subnet)
```

```bash
# Create SSH tunnel
ssh -L 5432:your-rds-endpoint:5432 ec2-user@bastion-public-ip

# Connect locally (tunnel forwards to RDS)
psql -h localhost -p 5432 -U postgres -d taskmanager
```

**Option 2 — SSM Session Manager:**
No SSH, no open ports. AWS SSM creates a secure tunnel through AWS's own network. Your EC2/ECS instance phones home to SSM; you connect through SSM without any inbound ports open.

```bash
aws ssm start-session \
  --target i-your-instance-id \
  --document-name AWS-StartPortForwardingSessionToRemoteHost \
  --parameters '{"host":["rds-endpoint"],"portNumber":["5432"],"localPortNumber":["5432"]}'
```

**Option 3 — Temporary public access:**
Make RDS publicly accessible + whitelist your IP in the security group. Quick for development, must be reverted when done.

---

## Security Groups

### What are Security Groups?

Security Groups are virtual firewalls attached to individual AWS resources (EC2 instances, RDS databases, ECS tasks, load balancers). They control which network traffic is allowed in and out of that specific resource.

**Key distinction from VPC/subnets:**
- VPC/subnet controls whether a network **route exists**
- Security Group controls whether traffic on that route is **permitted**

Both must allow traffic for a connection to succeed.

### How Security Groups work

Security Groups are **stateful** — if you allow inbound traffic on port 80, the response traffic is automatically allowed out, even without an explicit outbound rule. You don't need to manage both directions.

Rules are evaluated collectively — if any rule allows the traffic, it's permitted. There is no explicit deny in security groups (unlike NACLs). If no rule matches, traffic is denied.

### Security Groups in this project

**`taskmanager-alb-sg`** — ALB security group
```
Inbound:
  HTTP  port 80   from 0.0.0.0/0  (anyone can reach ALB on HTTP)
  HTTPS port 443  from 0.0.0.0/0  (anyone can reach ALB on HTTPS)

Outbound:
  All traffic (default)
```

**`taskmanager-ecs-sg`** — ECS container security group
```
Inbound:
  TCP port 8000  from taskmanager-alb-sg  (only ALB can reach containers)

Outbound:
  All traffic (default — needed to reach RDS, ECR, Secrets Manager)
```

**`taskmanager-rds-sg`** — RDS security group
```
Inbound:
  PostgreSQL port 5432  from taskmanager-ecs-sg  (only ECS can reach DB)

Outbound:
  All traffic (default)
```

### Referencing security groups as sources

Instead of specifying IP addresses in rules, you can reference another security group as the source. This means: "allow traffic from any resource that has this security group attached."

This is much better than IP-based rules because:
- Container IPs change on every restart (Fargate assigns new IPs)
- You don't need to update rules when infrastructure changes
- It clearly expresses intent ("ECS can reach RDS" vs "10.0.1.5 can reach RDS")

### The defense-in-depth model

Security Groups and VPC subnets together create layered security:

```
Layer 1: Private subnet        — no route from internet to RDS
Layer 2: RDS Security Group    — only port 5432 from ECS SG allowed
Layer 3: DB credentials        — username + password required

An attacker must bypass all three layers.
```

---

## 5. EC2 — Elastic Compute Cloud <a name="ec2"></a>

### What is EC2?

EC2 (Elastic Compute Cloud) is AWS's virtual machine service. It gives you a server — CPU, RAM, network, and storage — that you can start, stop, and configure however you want. Every other AWS compute service is built on top of EC2 under the hood: ECS Fargate tasks run on EC2 instances AWS manages for you; RDS databases run on EC2 instances you can't see; ElastiCache nodes run on EC2 instances behind the scenes.

Understanding EC2 is essential even if you never manage an instance directly, because:
- EC2 concepts (instance types, AMIs, EBS, security groups, IAM instance profiles) appear throughout AWS documentation for every service
- The instance metadata service (IMDS) is how ECS task roles deliver credentials to your application — understanding IMDS explains why boto3 can use AWS credentials inside a container without explicit keys
- EC2 is often the right tool for workloads that don't fit containers: legacy applications, GPU workloads, bastion hosts, custom networking configurations

**This project uses ECS Fargate rather than managing EC2 directly.** The EC2 section exists as foundational knowledge — it explains the concepts that underpin everything else.

### Instance types

EC2 offers hundreds of instance types. They follow a naming convention:

```
m7g.xlarge
│ │ │
│ │ └── size: nano, micro, small, medium, large, xlarge, 2xlarge, ...
│ └──── generation: 7 = 7th generation (newer = better price/performance)
└────── family: m = general purpose
```

**Instance families:**

| Family | Optimised for | Example use cases |
|---|---|---|
| `t` | Burstable CPU (low baseline, spikes allowed) | Development, low-traffic web apps, bastion hosts |
| `m` | Balanced CPU/RAM (general purpose) | Most web applications, API servers |
| `c` | Compute (high CPU/RAM ratio) | CPU-intensive workloads, encoding, scientific |
| `r` | Memory (high RAM/CPU ratio) | Large databases, in-memory caches, analytics |
| `g` | GPU | Machine learning inference, video encoding |
| `i` | Storage (NVMe SSDs) | High I/O databases, distributed file systems |
| `x` | Extreme memory | SAP HANA, large in-memory databases |

**Processor architectures:**
- No suffix (e.g. `m7`) — Intel x86
- `a` suffix (e.g. `m7a`) — AMD x86 (slightly cheaper, comparable performance)
- `g` suffix (e.g. `m7g`) — AWS Graviton (ARM). Best price/performance for most workloads; 40% cheaper than equivalent Intel. Requires ARM-compatible binaries — Docker images must be built for `linux/arm64`.

**For this project's workload:**
- API container: `t3.micro` or `t3.small` on EC2 (equivalent to the Fargate 0.25 vCPU / 512 MB configuration)
- Worker container: `t3.micro`
- Database host (if self-managed instead of RDS): `t3.medium` minimum

### AMIs — Amazon Machine Images

An AMI is a snapshot of an OS and its configuration — it's the template from which an EC2 instance boots. When you launch an instance, you choose:

1. Which AMI to start from (OS, pre-installed software)
2. Which instance type to run it on (CPU, RAM)

AWS provides official AMIs:

| AMI | Description |
|---|---|
| Amazon Linux 2023 | AWS's own Linux distro; best integration with AWS tools |
| Amazon Linux 2 | Previous generation; still widely used |
| Ubuntu 22.04 LTS | Most familiar Linux for developers |
| Windows Server 2022 | For Windows workloads |

For most server workloads, **Amazon Linux 2023** is the practical choice — it has the `aws-cli`, CloudWatch agent, and SSM agent pre-installed, gets security patches promptly, and costs slightly less than Ubuntu on the same instance type.

**Custom AMIs** — you can create your own AMI from a running instance. Useful for "baked" deployments where you install your application into the image before launch, rather than using user data scripts to install at runtime. This makes instance startup much faster (no software installation step) at the cost of AMI management complexity.

**AMI IDs are region-specific.** The same Ubuntu 22.04 image has a different ID in `eu-west-1` vs `eu-north-1`. Always look up the correct AMI ID for your target region.

### Key pairs — SSH access

When you launch an EC2 instance, you associate a **key pair** with it. The key pair consists of:
- **Public key** — AWS injects this into the instance's `~/.ssh/authorized_keys` on launch
- **Private key** — you download once at creation time (`.pem` file); AWS never stores it

To SSH into the instance:

```bash
# Set correct permissions on the key file (SSH refuses keys that are too permissive)
chmod 400 ~/Downloads/my-key.pem

# SSH into the instance
ssh -i ~/Downloads/my-key.pem ec2-user@<public-ip-or-dns>
```

Default usernames by AMI:
- Amazon Linux: `ec2-user`
- Ubuntu: `ubuntu`
- Debian: `admin`
- RHEL/CentOS: `ec2-user` or `centos`

**Key pair security:**
- Never commit the `.pem` file to version control
- If a key is compromised, terminate all instances using it and launch new ones with a new key
- For production, prefer **SSM Session Manager** over SSH — it requires no inbound ports (no port 22 in the security group) and all sessions are logged to CloudWatch

### EBS — Elastic Block Store

EC2 instances need storage. EBS (Elastic Block Store) is AWS's managed block storage — it behaves like an external hard drive attached to your instance.

**Key properties:**
- EBS volumes are attached to one instance at a time (standard volumes)
- They persist independently of the instance — stopping an instance does not delete the volume
- They exist in a specific Availability Zone — a volume in `eu-west-1a` can only attach to instances in `eu-west-1a`
- You can take snapshots (backups) of volumes at any time; snapshots are stored in S3 and are region-wide

**EBS volume types:**

| Type | Description | Use case |
|---|---|---|
| `gp3` | General Purpose SSD (latest generation) | Most workloads — OS volumes, web servers |
| `gp2` | General Purpose SSD (older) | Legacy; prefer gp3 for all new volumes |
| `io2` | Provisioned IOPS SSD | Databases requiring consistent high IOPS |
| `st1` | Throughput Optimised HDD | Big data, log processing, sequential reads |
| `sc1` | Cold HDD | Infrequent access, low cost |

For application servers: `gp3` (default for most AMIs). For RDS on ECS/EC2: `gp3`. For production databases with strict latency requirements: `io2`.

**Root volume vs additional volumes:**
Every instance has a root volume (where the OS lives). You can attach additional EBS volumes for data. For containerised applications (like this project), a larger root volume is usually sufficient — container images and logs live on the root EBS volume.

**Instance store (ephemeral storage):**
Some instance types have local NVMe SSDs (instance store) built into the physical host. This storage is extremely fast but **completely lost when the instance stops or terminates** — not just reboots. Never store anything you can't recreate on instance store. Useful for scratch space, temporary buffers, or caches that can be rebuilt.

### Elastic IPs

EC2 instances get a public IP address when launched (if in a public subnet with auto-assign enabled). But this IP changes every time the instance stops and starts — it's not fixed.

An **Elastic IP (EIP)** is a static public IPv4 address that you own until you release it. You allocate one from AWS and associate it with an instance. The IP stays the same across stops and starts.

**Important:** AWS charges for Elastic IPs that are **not associated with a running instance** (~$3.60/month per unattached EIP). Always release EIPs you're not using.

**When to use an EIP:**
- A server that must always be reachable at the same IP (e.g., a bastion host, a whitelisted IP for a third-party API)
- A server that clients have hardcoded its IP (can't use DNS)

**When NOT to use an EIP:**
- Behind an ALB — the ALB has a stable DNS name, individual instances don't need fixed IPs
- ECS Fargate tasks — tasks are ephemeral; use the ALB for stable addressing
- Anything that scales — you can't assign one EIP to multiple instances

For this project, no EIPs are needed. All traffic goes through the ALB which has a stable DNS name.

### User data scripts

User data is a script that runs automatically when an instance launches for the first time. It's the standard way to configure a freshly launched EC2 instance — install software, set configuration files, start services.

```bash
#!/bin/bash
# Install Docker
yum update -y
yum install -y docker
systemctl start docker
systemctl enable docker

# Install the application
aws s3 cp s3://my-bucket/app.tar.gz /tmp/
tar -xzf /tmp/app.tar.gz -C /opt/app
systemctl start myapp
```

The script runs as `root` on first boot only. If the instance is stopped and started again, user data does not re-run (unless you explicitly configure it to with `cloud-init` directives).

**User data vs custom AMI:** for simple configuration, user data is fine. If your setup takes more than a few minutes (compiling software, large downloads), consider baking a custom AMI with the software pre-installed — otherwise every new instance takes a long time to become ready.

**For containerised applications:** with Docker and ECS, user data is largely irrelevant. ECS handles pulling images and starting containers. User data is more relevant for traditional EC2-based deployments.

### Instance Metadata Service (IMDS)

The IMDS is a special HTTP endpoint accessible only from within an EC2 instance (or ECS Fargate task):

```
http://169.254.169.254/latest/meta-data/
```

It provides instance-specific data: the instance ID, region, security groups, and — most critically for this project — **IAM role credentials**.

When you attach an IAM role to an EC2 instance or ECS task, the credentials are served through IMDS. boto3 automatically queries this endpoint as part of its credential resolution chain:

```
1. Explicit credentials (aws_access_key_id argument)
2. Environment variables (AWS_ACCESS_KEY_ID)
3. ~/.aws/credentials file
4. ECS task role via metadata endpoint (http://169.254.170.2)  ← what production uses
5. EC2 instance profile via IMDS (http://169.254.169.254)
```

**This is why boto3 works in ECS without explicit credentials.** You set no `aws_access_key_id` in the client; boto3 hits the IMDS endpoint, gets temporary credentials for the task role, and uses those. The credentials rotate automatically every few hours — no manual key management.

**IMDSv2 (recommended):** the original IMDS (v1) was vulnerable to SSRF attacks — a malicious redirect inside the instance could trick the application into fetching credentials from IMDS and exposing them. IMDSv2 requires a session token, which must be obtained via a PUT request before any metadata GET. This breaks the SSRF attack pattern.

AWS now enforces IMDSv2 on all new instances by default. boto3 supports it transparently.

### Instance lifecycle

```
Pending → Running → Stopping → Stopped → Starting → Running
                             → Terminated (permanent)
```

**Running** — the instance is on and billable. You pay per second of running time.

**Stopped** — the OS is shut down, the EBS root volume is retained. You pay only for the EBS storage, not for compute. Use this to avoid charges when not actively using an instance.

**Terminated** — permanent deletion. The instance is gone. By default the root EBS volume is also deleted (controlled by the "delete on termination" flag set at launch). Use termination for instances you no longer need.

**Key rule:** stopping an instance does not erase its data (EBS persists). Terminating does (unless you change the default delete-on-termination setting). RDS "stopped" instances automatically restart after 7 days — this is an AWS limitation, not optional.

### EC2 vs ECS Fargate — why this project chose Fargate

This project runs FastAPI in ECS Fargate rather than on a self-managed EC2 instance. The trade-offs:

| | EC2 (self-managed) | ECS Fargate |
|---|---|---|
| **You manage** | OS, Docker, updates, scaling | Only your application code |
| **Startup time** | Minutes (OS boot + docker pull) | 30–60 seconds (faster) |
| **Pricing** | Pay per instance-hour (even idle) | Pay per second of task runtime |
| **Scaling** | Must configure Auto Scaling groups | ECS handles it |
| **SSH access** | Yes (for debugging) | No (use ECS Exec or CloudWatch) |
| **Custom networking** | Full control | Limited to awsvpc mode |
| **Spot instances** | Yes, with significant savings | Yes (Fargate Spot) |
| **Best for** | Persistent workloads, legacy apps | Containerised apps, variable traffic |

**Choose EC2 directly when:**
- Your application is not containerised and refactoring is out of scope
- You need persistent local state (files on disk that must survive restarts)
- You need full OS-level control (custom kernel modules, eBPF, GPU drivers)
- You have a bastion host or jump server requirement
- Your workload runs 24/7 at predictable load — reserved instances on EC2 are significantly cheaper than Fargate at sustained usage

**Choose Fargate when:**
- Your application is already containerised
- Traffic is variable (Fargate scales to zero, EC2 instances keep running)
- You want no OS management overhead
- You're early in a project and want to iterate quickly

### Pricing models

EC2 offers four pricing models, and choosing correctly is the single largest factor in your AWS bill:

**On-Demand** — pay per second, no commitment. Most expensive per unit of compute. Use for unpredictable workloads, short-term experiments, or anything you might terminate within a week.

**Reserved Instances (RI)** — commit to 1 or 3 years in exchange for 40–75% discount vs On-Demand. Payment options: All Upfront (biggest discount), Partial Upfront, No Upfront. Use for stable, predictable workloads you're confident will run continuously.

```
Example: m7g.medium, eu-west-1, Linux
On-Demand:          $0.047/hour  = ~$34/month
1-year RI (no upfront): $0.030/hour  = ~$22/month  (36% saving)
3-year RI (all upfront): ~$0.019/hour = ~$14/month  (60% saving)
```

**Savings Plans** — similar to RIs but more flexible. You commit to a dollar amount per hour (e.g., $10/hour of compute spend), and AWS applies a discount to any EC2, Fargate, or Lambda usage up to that amount. Easier to manage than RIs when your instance mix changes over time.

**Spot Instances** — AWS sells unused capacity at up to 90% discount vs On-Demand. The catch: AWS can reclaim Spot instances with 2 minutes' notice when they need the capacity back. Use for fault-tolerant, stateless workloads: batch processing, CI/CD build agents, ML training jobs. Never use Spot for your primary API server or database.

**For this project at production scale:**
- API and worker ECS services: Savings Plans (commit to a modest hourly compute amount, get ~30% discount)
- RDS: Reserved Instance (1-year, no-upfront if cash is tight) once traffic is stable
- ECS itself: can use Fargate Spot for the worker (worker jobs can be retried if interrupted), On-Demand or Savings Plans for the API

### The bastion host pattern

This project's RDS and Redis are in private subnets — no direct internet access. To connect from your laptop for debugging, you need a bridge into the VPC. A **bastion host** (also called a jump server) is a small EC2 instance in a public subnet that serves as that bridge.

```
Laptop → SSH → Bastion (public subnet) → RDS or Redis (private subnet)
```

**Setting one up:**

```bash
# Launch a t3.nano (cheapest possible) Amazon Linux 2023 instance
# in your VPC's public subnet, with:
#   - Key pair: your dev key pair
#   - Security group: allow SSH (port 22) from YOUR IP only — not 0.0.0.0/0
#   - Auto-assign public IP: enabled

# Create an SSH tunnel to RDS (runs in background)
ssh -i ~/.ssh/my-key.pem \
    -L 5432:your-rds-endpoint.eu-west-1.rds.amazonaws.com:5432 \
    -N -f \
    ec2-user@<bastion-public-ip>

# Now connect locally as if RDS were local
psql -h localhost -p 5432 -U postgres -d taskmanager
```

The `-L 5432:rds-endpoint:5432` flag creates a local port forward: connections to `localhost:5432` on your machine are tunnelled through the bastion to RDS. The `-N` flag means "don't execute any command, just forward" and `-f` sends it to the background.

**Stop and start the bastion only when needed** — a `t3.nano` costs ~$3.80/month running 24/7, but only $0 when stopped. Stop it after your debugging session.

**Prefer SSM Session Manager over bastion for production:**

```bash
# No SSH, no open ports needed — SSM tunnels through AWS's own network
aws ssm start-session \
  --target i-<instance-id> \
  --document-name AWS-StartPortForwardingSessionToRemoteHost \
  --parameters '{"host":["rds-endpoint"],"portNumber":["5432"],"localPortNumber":["5432"]}'
```

SSM requires the SSM agent on the instance (pre-installed on Amazon Linux 2023) and the `ssm:StartSession` IAM permission. No port 22 in the security group, no key pair management, all sessions logged to CloudWatch automatically.

### Common problems

**`Permission denied (publickey)` on SSH**

Three possible causes:
1. Wrong username — use `ec2-user` for Amazon Linux, `ubuntu` for Ubuntu, not `root`
2. Wrong key file — the `.pem` file must match the key pair selected at launch
3. Wrong permissions on the `.pem` file — run `chmod 400 my-key.pem`

**Instance unreachable despite public IP**

The security group does not allow inbound SSH (port 22) from your IP. Go to EC2 → Security Groups → the instance's security group → Inbound rules → add rule: Type SSH, Source: My IP. Note that your IP may change if you're on a dynamic connection — update the rule when it does.

**User data script didn't run / ran with errors**

Check the cloud-init output log on the instance:
```bash
cat /var/log/cloud-init-output.log
```
This contains the full stdout/stderr of your user data script. Common issues: wrong shebang line (must be `#!/bin/bash`), package not found (wrong package name for the AMI's package manager), permissions error.

**EBS volume full**

```bash
df -h        # check disk usage
du -sh /*    # find which directory is consuming space
```

Common culprits: Docker image cache (`docker system prune` to clean), application logs, database data directory. To expand an EBS volume: increase the volume size in the EC2 console, then expand the filesystem on the instance:

```bash
# For Amazon Linux 2023 / gp3 with ext4
sudo growpart /dev/xvda 1
sudo resize2fs /dev/xvda1

# For nvme-based instances
sudo growpart /dev/nvme0n1 1
sudo resize2fs /dev/nvme0n1p1
```

**Instance stuck in "stopping" state**

The OS is not responding to the shutdown signal (hung process, kernel issue). In the EC2 console: Instance State → Force Stop. This is equivalent to pulling the power cord — data in memory is lost but EBS data is preserved.

**Spot instance terminated unexpectedly**

AWS reclaimed the Spot capacity. Check the instance's "Spot interruption notice" (available via IMDS 2 minutes before termination) or CloudWatch Events. Design Spot workloads to checkpoint progress to S3 or a queue so they can resume after a new Spot instance launches.

---

## RDS

### What is RDS?

RDS (Relational Database Service) is AWS's managed database service. Instead of running PostgreSQL on an EC2 instance you manage yourself, RDS handles:

- Installation and configuration
- Automated backups (point-in-time recovery)
- Software patching and updates
- Failover to a standby replica (Multi-AZ)
- Storage scaling
- Monitoring and metrics

You still control the database content, schemas, users, and queries — RDS just manages the infrastructure underneath.

### Why use RDS instead of running your own PostgreSQL?

Running a database on EC2 means you're responsible for:
- OS patches (missing one = security vulnerability)
- PostgreSQL version upgrades
- Backup strategy and testing
- Disk space monitoring
- Replication setup for high availability

RDS handles all of this. The tradeoff: you pay more and have less control over the underlying OS. For most applications this is the right tradeoff.

### Key RDS concepts

**DB Instance** — the actual database server. You choose the instance type (CPU/RAM) and storage type/size.

**DB Subnet Group** — tells RDS which subnets it can use. Must span at least 2 AZs for high availability. Even for single-AZ deployments, AWS requires the subnet group to have multiple AZs.

**Parameter Group** — configuration settings for PostgreSQL (max connections, memory settings, etc.). The default parameter group works for most applications.

**Multi-AZ** — when enabled, RDS maintains a synchronous standby replica in a different AZ. If the primary fails, AWS automatically promotes the standby. No manual intervention needed. Doubles the cost.

**Read Replicas** — asynchronous copies of your database for read-heavy workloads. Your app reads from replicas, writes to primary. Not the same as Multi-AZ — replicas don't provide automatic failover.

### Storage types

**gp2** — General Purpose SSD. Good for most workloads. Performance scales with storage size (3 IOPS per GB, minimum 100 IOPS).

**gp3** — Newer General Purpose SSD. Better price/performance than gp2. You can independently scale IOPS and throughput.

**io1/io2** — Provisioned IOPS SSD. For high-performance databases that need consistent, low-latency I/O. More expensive.

**Magnetic** — Legacy. Don't use for new databases.

### RDS in this project

```
Engine:    PostgreSQL 16
Instance:  db.t3.micro (free tier)
Storage:   20 GB gp2
Subnet:    private subnets (no public access)
Multi-AZ:  No (learning environment)
Backups:   7 days (default)
```

**The database URL format for asyncpg:**
```
postgresql+asyncpg://username:password@endpoint:5432/database_name
```

The `+asyncpg` part tells SQLAlchemy to use the asyncpg driver instead of the default psycopg2. This is required for async Python applications.

### RDS pricing gotchas

- You pay for the instance even when it's stopped (after 7 days, stopped instances restart automatically)
- Storage cost is separate from instance cost
- I/O operations have a cost on gp2 (not on gp3)
- Data transfer out costs money
- Multi-AZ doubles the instance cost

For learning: use `db.t3.micro` (free tier eligible for 12 months, 750 hours/month).

---

## ECR

### What is ECR?

ECR (Elastic Container Registry) is AWS's managed Docker image registry. It's like Docker Hub, but private and integrated with AWS's IAM and security systems.

When you deploy to ECS, the service needs to pull your Docker image from somewhere. ECR is the natural choice because:

- ECS authenticates to ECR automatically via IAM roles (no credentials to manage)
- Images stay in your AWS account and region (faster pulls, no external dependency)
- Images are encrypted at rest
- Vulnerability scanning available
- Works with your existing Docker tooling

### Repository structure

ECR organizes images into **repositories**. Each repository holds multiple versions (tags) of the same image.

```
325460142433.dkr.ecr.eu-west-1.amazonaws.com/taskmanager/api:latest
│              │              │               │            │    │
account ID    region          registry        namespace   repo  tag
```

A tag like `latest` is just a pointer to a specific image digest. When you push `latest`, you're moving that pointer to the new image. The old image still exists (just untagged) until you delete it.

### Image tags vs digests

**Tags** are mutable labels (like `latest`, `v1.0`, `production`). Multiple tags can point to the same image. A tag can be moved to a different image by pushing again.

**Digests** are immutable content-addressed identifiers (`sha256:abc123...`). They never change. If you need to guarantee you're running an exact image, reference by digest not tag.

For production: use versioned tags (`v1.2.3` or git commit SHA) instead of `latest`. Mutable tags make it hard to know exactly what's deployed.

### Pushing images to ECR

```bash
# 1. Authenticate Docker to ECR (token expires in 12 hours)
aws ecr get-login-password --region eu-west-1 | \
  docker login --username AWS --password-stdin \
  325460142433.dkr.ecr.eu-west-1.amazonaws.com

# 2. Build your image
docker build -t taskmanager .

# 3. Tag with full ECR URL
docker tag taskmanager:latest \
  325460142433.dkr.ecr.eu-west-1.amazonaws.com/taskmanager/api:latest

# 4. Push
docker push \
  325460142433.dkr.ecr.eu-west-1.amazonaws.com/taskmanager/api:latest
```

### Image mutability

**Mutable tags (default):** you can overwrite the `latest` tag with a new push. Convenient for development, risky for production.

**Immutable tags:** once a tag is set, it cannot be overwritten. Any new push must use a new tag. Prevents accidental overwrites of production images.

### Lifecycle policies

ECR charges for storage. Without cleanup, old untagged images accumulate and cost money. Lifecycle policies automatically delete old images:

```json
{
  "rules": [
    {
      "rulePriority": 1,
      "description": "Keep last 10 images",
      "selection": {
        "tagStatus": "untagged",
        "countType": "imageCountMoreThan",
        "countNumber": 10
      },
      "action": { "type": "expire" }
    }
  ]
}
```

---

## ECS

### What is ECS?

ECS (Elastic Container Service) is AWS's container orchestration service. It runs your Docker containers and handles:

- Pulling images from ECR
- Starting containers with the right configuration
- Health checking containers and restarting failed ones
- Scaling the number of running containers
- Draining connections before stopping containers during deployments
- Integrating with ALB for load balancing

### ECS vs Kubernetes

ECS is AWS-proprietary. Kubernetes (EKS on AWS) is open-source and portable. 

ECS is simpler, cheaper, and integrates more tightly with AWS services. If you're only running on AWS and don't need Kubernetes-specific features, ECS is the better choice. If you need to run the same orchestration on multiple clouds or on-premise, use Kubernetes.

### Launch types

**EC2 launch type:** ECS runs your containers on EC2 instances you manage. You provision and maintain the instances — patching OS, managing capacity, etc.

**Fargate launch type:** AWS manages the underlying infrastructure. You define CPU and memory requirements; AWS handles the rest. You pay per second of container runtime. No servers to manage.

For most workloads, Fargate is the right choice. You pay a premium (~20-30% more than EC2) but eliminate operational overhead completely.

### Core ECS concepts

**Cluster** — a logical grouping of tasks and services. Think of it as your application's namespace. Resources within a cluster can communicate.

**Task Definition** — a blueprint for your container. Defines:
- Docker image to use
- CPU and memory allocation
- Port mappings
- Environment variables
- IAM roles
- Logging configuration
- Health check command

Task definitions are versioned. Every change creates a new revision. You can roll back by deploying an older revision.

**Task** — a running instance of a task definition. One task = one set of containers (can be multiple containers in one task if needed). Fargate tasks get their own dedicated compute resources.

**Service** — maintains a desired number of running tasks. If a task crashes, the service starts a replacement. Services also handle rolling deployments — starting new tasks before stopping old ones.

### Task Definition in detail

```json
{
  "family": "taskmanager",
  "cpu": "256",
  "memory": "512",
  "networkMode": "awsvpc",
  "requiresCompatibilities": ["FARGATE"],
  "executionRoleArn": "arn:aws:iam::...:role/ecsTaskExecutionRole",
  "taskRoleArn":      "arn:aws:iam::...:role/ECSTaskRole",
  "containerDefinitions": [
    {
      "name": "api",
      "image": "325460142433.dkr.ecr.eu-west-1.amazonaws.com/taskmanager/api:v2",
      "portMappings": [{"containerPort": 8000, "protocol": "tcp"}],
      "environment": [...],
      "logConfiguration": {
        "logDriver": "awslogs",
        "options": {
          "awslogs-group": "/ecs/taskmanager",
          "awslogs-region": "eu-west-1",
          "awslogs-stream-prefix": "ecs"
        }
      }
    }
  ]
}
```

**CPU and memory units:**
- 256 CPU units = 0.25 vCPU
- 512 MB memory
- Fargate pricing is based on these values

**networkMode: awsvpc** — each Fargate task gets its own Elastic Network Interface with its own private IP. This is required for Fargate and is what allows security groups to be applied at the task level.

### The two ECS roles — the most commonly missed step

Every ECS task definition has two completely separate role fields. Confusing them or omitting one is the single most common ECS mistake — the container starts but all AWS API calls fail.

```
Task Definition
├── executionRoleArn  →  ecsTaskExecutionRole   (used by ECS infrastructure)
└── taskRoleArn       →  ECSTaskRole            (used by your application code)
```

In the ECS console when creating or editing a task definition, these appear as two separate dropdowns:

```
Task execution role:  [ecsTaskExecutionRole ▾]
Task role:            [ECSTaskRole          ▾]
```

**`ecsTaskExecutionRole` — the launch role**

Used by the ECS agent *before* your code runs, to get the container started:
- Pull the Docker image from ECR
- Read secrets from Secrets Manager and inject them as environment variables
- Create the CloudWatch log stream for the awslogs driver

If this role is missing or has wrong permissions, the container **never starts**. You'll see the ECS deployment fail immediately.

Permissions it needs:
```json
{
  "Action": [
    "ecr:GetAuthorizationToken",
    "ecr:BatchGetImage",
    "ecr:GetDownloadUrlForLayer",
    "secretsmanager:GetSecretValue",
    "logs:CreateLogStream",
    "logs:PutLogEvents"
  ]
}
```

AWS provides a managed policy `AmazonECSTaskExecutionRolePolicy` that covers ECR and CloudWatch. Secrets Manager access must be added as an inline policy (it's not in the managed policy).

**`ECSTaskRole` — the application role**

Used by your **running application code** (boto3) to call AWS services:
- S3 — presigned URLs, object upload/download/delete
- SQS — publish messages to the notification queue
- SES — send emails (worker only)
- CloudWatch — emit custom metrics, write to the application log group

If this role is missing or left empty, the container starts fine and serves requests — until any boto3 call is made, at which point you get `NoCredentialsError` or `AccessDenied`.

boto3 finds these credentials via the ECS metadata endpoint (`http://169.254.170.2`) — the same IMDS mechanism described in the EC2 section. This is why the `or None` pattern is used throughout the service files: passing an empty string as `aws_access_key_id` bypasses the metadata endpoint lookup; passing `None` lets boto3 fall through to the task role.

**What happens if you only have `ecsTaskExecutionRole` and no `ECSTaskRole`:**

```
Container starts ✓  (executionRole pulled the image and read secrets)
/health → 200 ✓    (no AWS calls needed)
POST /tasks → 200 ✓ (database only)
POST /tasks/{id}/attachments/upload-url → 500 ✗
  AccessDenied: User: arn:aws:sts::...:assumed-role/ecsTaskExecutionRole/...
                is not authorized to perform: s3:PutObject
```

The error message reveals the mistake — the S3 call is being made under `ecsTaskExecutionRole`, which means `taskRoleArn` was never set, so boto3 fell back to the execution role's credentials instead.

**The cluster itself has no role.** Roles are assigned only at the task definition level. The cluster is just a logical grouping — a namespace for services and tasks. When you create a cluster in the console, there is no role field.

### Service configuration

When creating a service, the key decisions are:

**Desired count** — how many tasks to run simultaneously. For production: at least 2 (one per AZ for high availability).

**Deployment configuration** — how rolling deployments work:
- `minimumHealthyPercent: 100` means never take tasks below 100% during deployment (zero downtime, but needs extra capacity)
- `maximumPercent: 200` means can run up to 200% during deployment (runs old and new simultaneously while switching)

**Deployment circuit breaker** — if new tasks keep failing to start, ECS automatically rolls back to the previous version. This prevents bad deployments from taking down your service.

### Networking for Fargate

In `awsvpc` mode, each task gets its own IP from your VPC subnet. You specify which subnets to place tasks in and which security groups to apply.

For public subnets with `assignPublicIp: ENABLED`, tasks get both a private IP (from your VPC) and a public IP (reachable from internet). Without a public IP in a public subnet, the task can't reach ECR or CloudWatch to pull images and write logs.

For private subnets, you need either NAT Gateway or VPC Endpoints for the task to reach AWS services.

### CloudWatch Logs integration

ECS automatically sends container stdout/stderr to CloudWatch Logs when configured with `awslogs` log driver. Log groups are organized as:

```
/ecs/taskmanager
  └── ecs/api/task-id-1
  └── ecs/api/task-id-2
```

You can view logs in the ECS console directly (it queries CloudWatch behind the scenes) or query them in CloudWatch Logs Insights with SQL-like syntax.

### Migrations on startup

This project runs `alembic upgrade head` at startup via subprocess before the application starts serving requests. This works for single-container deployments.

**The problem at scale:** if you run 3 containers, all 3 try to run migrations simultaneously. Alembic uses a lock table (`alembic_version`) to prevent this, but simultaneous startup can still cause issues.

**Production approach:** run migrations as a separate ECS task before deploying the new service version. In a CI/CD pipeline:

```
1. Build new image → push to ECR
2. Run ECS task: alembic upgrade head (wait for completion)
3. Update ECS service with new image
```

---

## ALB

### What is an ALB?

ALB (Application Load Balancer) is a managed Layer 7 (HTTP/HTTPS) load balancer. It sits in front of your application and:

- Distributes incoming requests across multiple container instances
- Terminates SSL/TLS (handles HTTPS so your containers don't have to)
- Performs health checks and stops sending traffic to unhealthy targets
- Provides a stable DNS name (your container IPs change; ALB DNS doesn't)
- Enables path-based and host-based routing

### Why you need an ALB

Without an ALB:
- Your app is reachable only via the container's public IP
- That IP changes every time ECS restarts the task
- You can't run multiple containers (no load distribution)
- You can't easily add HTTPS

With an ALB:
- Stable DNS name that never changes
- Traffic distributed across multiple healthy containers
- SSL termination handled at the ALB level
- Health check integration removes unhealthy containers automatically

### ALB components

**Load Balancer** — the top-level resource. Has a DNS name, is deployed across multiple AZs. Has one or more listeners.

**Listener** — listens on a specific port/protocol combination (e.g., HTTPS:443). Has rules that determine where to send traffic.

**Listener Rules** — conditions + actions. Default rule forwards all traffic to a target group. Advanced rules can route based on URL path (`/api/*` → API service, `/admin/*` → admin service) or HTTP headers.

**Target Group** — a pool of targets (IP addresses for Fargate) that receive traffic. The ALB checks each target's health and only sends traffic to healthy ones.

**Health Check** — ALB periodically calls your health endpoint (`/health`) to verify the target is alive. If a target fails the health check `unhealthyThresholdCount` times, it's removed from rotation.

### Target types

**Instance** — EC2 instance IDs. Used with EC2 launch type.

**IP** — IP addresses. Required for Fargate because containers don't have fixed EC2 instances. ECS automatically registers/deregisters container IPs when tasks start/stop.

**Lambda** — invoke a Lambda function for each request.

### Health check configuration

```
Path:                 /health
Protocol:             HTTP
Healthy threshold:    2    (2 successful checks = healthy)
Unhealthy threshold:  3    (3 failed checks = unhealthy)
Timeout:              5s   (wait 5s for response)
Interval:             30s  (check every 30s)
Success codes:        200  (only 200 = healthy)
```

The `/health` endpoint in FastAPI:
```python
@app.get("/health")
async def health_check():
    return {"status": "ok"}
```

No database call — the endpoint responds immediately even if the database is unreachable. This is intentional: ALB health checks determine if the container is running, not if the database is healthy.

### HTTPS termination

ALB handles SSL/TLS termination. This means:
- Users connect to ALB over HTTPS (encrypted)
- ALB decrypts the traffic
- ALB forwards to your containers over HTTP (unencrypted, internal)

Your containers never deal with SSL certificates or TLS handshakes. This simplifies your application and centralizes certificate management.

**HTTP to HTTPS redirect:**
```
Listener: HTTP:80
Rule: Redirect to HTTPS:443
```

Add this after setting up HTTPS so users who visit `http://` are automatically redirected to `https://`.

### Sticky sessions

By default, ALB distributes requests across all healthy targets. Each request can go to a different container. Your application must be stateless (no in-memory session state) for this to work correctly.

If you need session affinity, enable sticky sessions on the target group. ALB sets a cookie and routes returning users to the same container. Generally avoid this — design stateless applications instead.

---

## ACM

### What is ACM?

ACM (AWS Certificate Manager) is a managed SSL/TLS certificate service. It provides and renews certificates for use with AWS services like ALB, CloudFront, and API Gateway.

### Why use ACM instead of Let's Encrypt?

Let's Encrypt is free and excellent for self-managed servers. But for ALB, ACM is simpler:

- Free (no cost for certificates used with AWS services)
- Automatic renewal (certificates renew automatically, no cron jobs)
- Native integration with ALB (one-click attachment)
- No private key management (AWS handles it, you never see the key)

The tradeoff: ACM certificates can only be used with AWS services. You can't export and install them on your own server.

### Domain validation

To prove you own the domain, ACM needs you to verify control. Two methods:

**DNS validation (recommended):** Add a CNAME record to your domain's DNS. ACM checks for the record periodically. Once found, the certificate is issued. Supports automatic renewal as long as the CNAME stays in place.

**Email validation:** ACM sends an email to the domain's administrative contacts. You click a link to approve. Requires manual action for each renewal.

### Certificate regions

ACM certificates are region-specific. A certificate in `eu-west-1` can only be used with resources in `eu-west-1`. Exception: CloudFront requires certificates in `us-east-1` regardless of where your origin is.

### Certificate attachment to ALB

After certificate issuance, attach it to the ALB HTTPS listener:

```
ALB → Listeners → HTTPS:443 → Edit → Default SSL/TLS certificate
  → select your ACM certificate
```

The ALB uses the certificate to establish HTTPS connections with clients. Your containers see regular HTTP traffic — they're completely unaware of TLS.

---

## Secrets Manager

### What is Secrets Manager?

Secrets Manager is AWS's service for storing sensitive configuration values — database passwords, API keys, JWT signing keys, and other credentials that should not be hardcoded or stored in plaintext.

### Why not use environment variables in task definitions?

Environment variables in ECS task definitions are visible to anyone with IAM access to view task definitions. They appear in plaintext in the AWS Console, CLI output, and API responses. If someone's IAM credentials are compromised, they can read all your secrets.

Secrets Manager:
- Encrypts secrets at rest using KMS
- Access controlled via IAM policies (only specific roles can read specific secrets)
- Audit trail in CloudTrail (who read which secret and when)
- Automatic rotation support for database passwords
- Version history

### Secret types

**Key/value pairs** — multiple key-value entries stored as a JSON object. This is what this project uses — all environment variables in one secret.

**Plaintext** — a single string value (an API key, a password).

**RDS credentials** — special integration where AWS can automatically rotate the password and update both the secret and the RDS instance.

### Secret naming

Use a hierarchical naming convention:
```
myapp/prod/database
myapp/prod/api-keys
myapp/staging/database
```

This makes IAM policies clean:
```json
"Resource": "arn:aws:secretsmanager:*:*:secret:myapp/prod/*"
```

### Accessing secrets from ECS

Two approaches:

**Environment variable injection (used in this project):**
ECS reads the secret at container startup and injects values as environment variables. The application sees them as regular env vars and doesn't need AWS SDK code.

In task definition:
```json
{
  "name": "DATABASE_URL",
  "valueFrom": "arn:aws:secretsmanager:eu-west-1:325460142433:secret:taskmanager/prod:DATABASE_URL::"
}
```

Format: `SECRET_ARN:JSON_KEY::` — the two colons at the end specify version stage and version ID (both empty = latest version).

**SDK access (application code):**
Your application calls Secrets Manager directly using boto3:

```python
import boto3
import json

client = boto3.client('secretsmanager', region_name='eu-west-1')
response = client.get_secret_value(SecretId='taskmanager/prod')
secrets = json.loads(response['SecretString'])
database_url = secrets['DATABASE_URL']
```

This is more flexible but requires the AWS SDK and adds latency to startup.

### Required IAM permissions

The ECS execution role needs permission to read the secret:

```json
{
  "Effect": "Allow",
  "Action": "secretsmanager:GetSecretValue",
  "Resource": "arn:aws:secretsmanager:eu-west-1:325460142433:secret:taskmanager/prod*"
}
```

Note the `*` at the end of the ARN — AWS appends a 6-character suffix to secret ARNs (`taskmanager/prod-AbCdEf`), so you need the wildcard to match.

### Secret rotation

For database passwords, Secrets Manager can automatically rotate credentials:
1. Generate a new password
2. Update the database user's password in RDS
3. Update the secret value
4. Any application reading the secret gets the new password automatically

This eliminates the risk of long-lived static passwords. Set up rotation intervals (e.g., every 30 days) for production databases.

---

## S3

### What is S3?

S3 (Simple Storage Service) is AWS's object storage service. It stores files — called **objects** — in containers called **buckets**. Unlike a filesystem, there are no real directories; the `/` in key names is just a convention. Every object is addressed by its key, like `attachments/task-id/file.pdf`.

S3 is one of the oldest and most reliable AWS services. It is used in this project to store task file attachments — screenshots, documents, or any file a user wants to attach to a task.

### Why S3 instead of storing files on the server?

Storing files on the ECS container's local filesystem is wrong for multiple reasons:

- **Containers are ephemeral.** When ECS restarts a task (deployment, crash, scaling), the local filesystem is wiped. All files are lost.
- **Multiple containers can't share local files.** If you run 2 ECS tasks, a file uploaded to task A is invisible to task B.
- **Storage doesn't scale.** ECS Fargate has no persistent disk — it only has ephemeral container storage.

S3 solves all three problems: it is persistent, shared, and scales to any size automatically.

### Core S3 concepts

**Bucket** — a globally unique named container for objects. Bucket names are unique across all AWS accounts worldwide. One bucket per application environment is the norm (`taskmanager-attachments-prod`, `taskmanager-attachments-staging`).

**Object** — a file stored in S3. Consists of:
- **Key** — the full "path" of the object (e.g. `attachments/uuid/photo.jpg`)
- **Value** — the raw bytes of the file
- **Metadata** — HTTP headers like Content-Type, Content-Length, plus custom key-value pairs
- **ETag** — MD5 hash of the object content, used for integrity checks

**Region** — buckets are created in a specific AWS region. Objects are stored only in that region. Always create the bucket in the same region as your application to avoid cross-region data transfer costs and latency.

**Storage classes** — S3 offers multiple tiers with different cost/availability tradeoffs:

| Class | Use case | Retrieval |
|---|---|---|
| S3 Standard | Frequently accessed files | Immediate |
| S3 Standard-IA | Infrequent access (backups) | Immediate, higher per-request cost |
| S3 Glacier Instant | Archives accessed occasionally | Immediate but expensive |
| S3 Glacier Flexible | Long-term archives | Minutes to hours |
| S3 Intelligent-Tiering | Unknown access patterns | Automatic tier switching |

For application file attachments: **S3 Standard**. For database backups or audit logs: **S3 Standard-IA**.

### Bucket configuration

**Block Public Access** — four settings that prevent objects from being publicly readable. All four should be **ON** for application buckets. Presigned URLs bypass this setting — they grant temporary access without making the bucket public.

**Versioning** — when enabled, S3 keeps every version of every object. Deleting an object creates a "delete marker" rather than actually removing it. Useful for compliance or accidental deletion recovery. Adds storage cost.

**Server-side encryption** — all objects encrypted at rest. Three options:
- **SSE-S3** — AWS manages the keys. Free. Sufficient for most applications.
- **SSE-KMS** — you control the KMS key. Adds audit trail and key rotation. ~$1/month per key + API call costs.
- **SSE-C** — you provide the key on every request. Rarely used.

This project uses SSE-S3 (default, free).

**Lifecycle rules** — automatically transition or delete objects after a time period. Example: delete objects in `attachments/` after 365 days. Prevents storage costs from growing indefinitely.

### Presigned URLs — the core pattern

The naive approach to file uploads is to route the file through your server:

```
Client → POST /upload (file bytes) → FastAPI → boto3.put_object → S3
```

This is wrong for production:
- Every uploaded file passes through your container's memory
- Large files exhaust container RAM (ECS Fargate has a fixed memory limit)
- Your API server becomes a bandwidth bottleneck
- FastAPI has request size limits

The correct approach is **presigned URLs**:

```
1. Client → POST /upload-url → FastAPI → generate presigned URL → return URL
2. Client → PUT {presigned URL} with file bytes → S3 directly
3. Client → POST /register → FastAPI → record S3 key in DB
```

The file **never touches your server**. S3 handles the bandwidth, and the presigned URL is a time-limited cryptographic token that authorizes exactly one operation on exactly one object.

**How presigned URLs work:**

A presigned URL is a regular HTTPS URL with extra query parameters that contain a signature:

```
https://bucket.s3.eu-north-1.amazonaws.com/key
  ?X-Amz-Algorithm=AWS4-HMAC-SHA256
  &X-Amz-Credential=AKID/date/region/s3/aws4_request
  &X-Amz-Date=20260418T000000Z
  &X-Amz-Expires=300
  &X-Amz-SignedHeaders=host
  &X-Amz-Signature=abc123...
```

The signature is an HMAC-SHA256 computed using the secret key over the canonical request (method + URL + headers + expiry). S3 recomputes this signature on the server side using the same secret key — if they match, access is granted.

**Key properties:**
- Time-limited (`X-Amz-Expires=300` = expires in 5 minutes for upload)
- Operation-specific (a PUT presigned URL cannot be used for GET)
- Key-specific (the URL only works for the exact S3 key it was generated for)
- No credentials required on the client — the signature is embedded in the URL

### Presigned URL implementation in this project

**`app/services/s3.py`** encapsulates all S3 operations:

```python
# Generate upload URL — client uses this to PUT directly to S3
async def presigned_upload_url(task_id, filename, content_type, expires=300):
    s3_key = f"attachments/{task_id}/{uuid.uuid4()}/{filename}"
    url = await asyncio.to_thread(_generate_upload_url, s3_key, expires)
    return s3_key, url

# Generate download URL — short-lived, included in API responses
async def presigned_download_url(s3_key, expires=3600):
    return await asyncio.to_thread(_generate_download_url, s3_key, expires)
```

**Why `asyncio.to_thread`?** boto3 is synchronous. Calling it directly in an async FastAPI handler would block the event loop, preventing other requests from being served. `asyncio.to_thread` runs the blocking call in a thread pool executor, freeing the event loop while the boto3 call executes.

**Key naming convention:**
```
attachments/{task_id}/{uuid}/{filename}
```
- `attachments/` — top-level prefix, used in IAM resource policies
- `{task_id}` — groups all files for one task together
- `{uuid}` — prevents filename collisions if the same filename is uploaded twice
- `{filename}` — preserved for human readability and Content-Disposition headers

### boto3 client configuration

Three required settings for presigned URLs to work correctly:

```python
boto3.client(
    "s3",
    region_name=settings.AWS_REGION,
    endpoint_url=f"https://s3.{settings.AWS_REGION}.amazonaws.com",  # (1)
    config=Config(signature_version="s3v4"),                          # (2)
    aws_access_key_id=...,                                            # (3)
    aws_secret_access_key=...,
)
```

**(1) Regional endpoint** — without this, boto3 generates presigned URLs pointing to `s3.amazonaws.com` (the global endpoint). The global endpoint redirects to the correct region via HTTP 302. Presigned URLs cannot follow redirects — the signature is tied to the original URL, so the redirect breaks the signature. Always use the regional endpoint: `s3.{region}.amazonaws.com`.

**(2) Signature Version 4** — AWS has two signing algorithms. SigV2 is legacy and rejected by most regions. SigV4 (`AWS4-HMAC-SHA256`) is required for all regions created after 2014, including eu-north-1. Without this config, boto3 may default to SigV2 and S3 returns `InvalidRequest`.

**(3) Credentials** — for local development, explicit access key + secret. For ECS production, omit these entirely and boto3 automatically uses the task IAM role via the instance metadata service.

### IAM setup

Two separate IAM identities need S3 access, for different reasons:

**Local development — IAM user `taskmanager-local-dev`:**

```json
{
  "Effect": "Allow",
  "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject",
             "s3:HeadObject", "s3:ListBucket"],
  "Resource": [
    "arn:aws:s3:::taskmanager-attachments-prod",
    "arn:aws:s3:::taskmanager-attachments-prod/*"
  ]
}
```

Uses long-lived access keys stored in `.env`. Never commit these to git.

**Production ECS — `ECSTaskRole`:**

Same policy attached to the role. The ECS task definition references this role via `taskRoleArn`. boto3 inside the container fetches temporary credentials automatically from the instance metadata endpoint (`169.254.170.2`) — no keys in environment variables or Secrets Manager.

**The credential resolution chain** — boto3 checks these in order until it finds credentials:
1. Explicit `aws_access_key_id` / `aws_secret_access_key` arguments
2. Environment variables `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`
3. AWS config file (`~/.aws/credentials`)
4. ECS task role via metadata endpoint ← what production uses
5. EC2 instance profile

This is why the same code works locally (env vars) and in ECS (task role) without any changes.

### CORS configuration

When a browser uploads directly to S3 via a presigned URL, the browser enforces CORS. Without a CORS policy on the bucket, the browser blocks the PUT request before it's even sent.

Bucket → **Permissions** → **CORS**:

```json
[
  {
    "AllowedHeaders": ["*"],
    "AllowedMethods": ["PUT", "GET"],
    "AllowedOrigins": ["https://your-frontend-domain.com"],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3000
  }
]
```

`ExposeHeaders: ETag` — browsers don't expose response headers to JavaScript by default. Adding ETag to this list lets your frontend verify the upload completed correctly by comparing the returned ETag to the file's MD5.

**CORS only applies to browser requests.** Server-to-server requests (boto3 calling S3, curl, mobile apps) are not subject to CORS — CORS is a browser security mechanism.

### S3 in this project

```
Bucket:          taskmanager-attachments-prod
Region:          eu-north-1
Encryption:      SSE-S3 (default)
Versioning:      Off
Public access:   Blocked
Key prefix:      attachments/{task_id}/{uuid}/{filename}
Upload URL TTL:  300 seconds (5 minutes)
Download URL TTL: 3600 seconds (1 hour)
```

**API endpoints added:**

```
POST /api/v1/tasks/{task_id}/attachments/upload-url
  → returns presigned PUT URL + s3_key (step 1 of upload)

POST /api/v1/tasks/{task_id}/attachments
  → registers attachment in DB after upload (step 3 of upload)
  → verifies object exists in S3 before recording (HeadObject check)

GET /api/v1/tasks/{task_id}/attachments
  → lists attachments with fresh presigned download URLs

DELETE /api/v1/attachments/{attachment_id}
  → deletes from S3 first, then removes DB record
```

**DB table:**

```sql
CREATE TABLE task_attachments (
    id           UUID PRIMARY KEY,
    task_id      UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    uploader_id  UUID NOT NULL REFERENCES users(id),
    s3_key       VARCHAR(1024) NOT NULL,
    filename     VARCHAR(255) NOT NULL,
    content_type VARCHAR(128) NOT NULL,
    size_bytes   INTEGER,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
```

The `s3_key` is the only S3-related field stored. Download URLs are generated fresh on every API response (they expire, so storing them would be useless). Deleting a task cascades to delete all its attachments via `ON DELETE CASCADE`.

### S3 pricing

```
Storage:            $0.023 per GB/month (Standard)
PUT requests:       $0.005 per 1,000 requests
GET requests:       $0.0004 per 1,000 requests
Data transfer out:  $0.09 per GB (first 10 TB/month)
Data transfer in:   Free
```

For this application with low usage: **< $1/month**.

Presigned URL uploads are free from a data transfer perspective — the client uploads directly to S3, and inbound transfer to S3 is always free. You only pay for the PUT request ($0.005 per 1,000) and storage.

### Lifecycle policy — preventing storage bloat

Without cleanup, every uploaded file stays in S3 forever. Add a lifecycle rule to expire old files:

S3 Console → bucket → **Management** → **Create lifecycle rule**:

```
Rule name:   expire-old-attachments
Prefix:      attachments/
Action:      Expire current versions after 365 days
             Delete incomplete multipart uploads after 7 days
```

The multipart upload cleanup is important — if a client starts a multipart upload and abandons it (browser crash, network drop), S3 keeps the uploaded parts indefinitely and charges for their storage. The 7-day cleanup rule prevents this.

---

## 13. SQS — Simple Queue Service

### What is SQS?

Amazon SQS is a fully managed message queue service. It lets different parts of your application communicate asynchronously — one component puts a message into a queue, another component reads and processes it later, independently.

**Why a queue instead of a direct call?**

Without a queue, sending an email on task assignment would look like this:

```
Client → FastAPI → SES (blocks until email is sent) → response to client
```

Problems with this approach:
- SES call could take 100–500 ms, adding latency to every task update
- If SES is temporarily unavailable, the task update fails — even though the data was saved correctly
- If the API process restarts mid-send, the email is lost
- You cannot retry failed sends without re-triggering the whole endpoint

With SQS between FastAPI and SES:

```
Client → FastAPI → SQS (put message) → immediate response to client
                             ↓
                       Worker (separate process) → SES
```

FastAPI returns a response in milliseconds. The worker processes the message independently. If SES is down, the message stays in the queue and the worker retries. If the worker crashes mid-process, SQS re-delivers the message after the visibility timeout expires.

### FIFO vs Standard queues

SQS offers two queue types:

| Feature | Standard | FIFO |
|---|---|---|
| Delivery order | Best-effort (mostly ordered) | Strict first-in, first-out |
| Delivery guarantee | At-least-once (rare duplicates) | Exactly-once |
| Throughput | Unlimited | 300 msg/s (3,000 with batching) |
| Price | Lower | Higher |

This project uses **FIFO** to avoid sending duplicate notification emails if SQS has a delivery hiccup. For an email notification system, sending the same email twice is a worse user experience than the slightly lower throughput ceiling.

### Dead-letter queue (DLQ)

A dead-letter queue is a second queue that receives messages the main queue could not process successfully.

How it works:
1. Worker receives message → processes → deletes it. Normal path.
2. Worker receives message → processing fails → **does not delete** → SQS re-delivers after `VisibilityTimeout` seconds.
3. After `MaxReceiveCount` failed attempts (configured on the main queue), SQS moves the message to the DLQ automatically.
4. Messages in the DLQ sit there until you inspect and handle them manually.

This project's configuration:
```
Main queue:  taskmanager-notifications.fifo   (eu-west-1)
DLQ:         taskmanager-notifications-dlq.fifo  (same region)
MaxReceiveCount: 3   — after 3 failed deliveries, message goes to DLQ
```

**Why not just discard failed messages?** The DLQ is a safety net. If a bug in the worker causes all messages to fail, you don't lose the notification data — it's in the DLQ waiting for you to fix the bug and replay it.

### Core concepts

**MessageGroupId** — required for FIFO queues. Messages with the same `MessageGroupId` are delivered in order. We use `"notifications"` as a constant group ID, so all notifications are ordered globally. If you needed per-user ordering (user A's notifications don't block user B's), you'd use the user ID as the group ID.

**MessageDeduplicationId** — required for FIFO queues. SQS uses this to detect and discard duplicate sends within a 5-minute window. We use `str(uuid.uuid4())` so every message is unique by design — we're relying on FIFO's exactly-once semantics at the delivery layer, not the deduplication window.

**VisibilityTimeout** — when a consumer receives a message, SQS hides it from all other consumers for `VisibilityTimeout` seconds. This prevents two workers from processing the same message simultaneously. If the consumer doesn't delete the message before the timeout expires, SQS makes it visible again and it's re-delivered. Set this to longer than your maximum processing time.

**Long polling** — `WaitTimeSeconds=20` tells SQS to hold the connection open for up to 20 seconds if the queue is empty, returning immediately when a message arrives. Without long polling (short polling), the worker would call `receive_message`, get an empty response instantly, and loop — burning API calls and money. Long polling reduces costs significantly for low-traffic queues.

### How it's implemented in this project

#### Queue creation (AWS console)

SQS Console → **Create queue**:
```
Type:               FIFO
Name:               taskmanager-notifications.fifo
                    (FIFO queues must end in .fifo)
Visibility timeout: 30 seconds
Message retention:  4 days (default)
Delivery delay:     0
Content-based deduplication: OFF
                    (we provide explicit MessageDeduplicationId)
```

Enable dead-letter queue:
```
Dead-letter queue:  taskmanager-notifications-dlq.fifo
MaxReceiveCount:    3
```

> Note: the DLQ must be created first as a separate FIFO queue with no redrive policy, then referenced when creating the main queue.

#### `app/services/sqs.py`

```python
@lru_cache(maxsize=1)
def _sqs_client():
    return boto3.client(
        "sqs",
        region_name=settings.SQS_REGION,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID or None,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY or None,
        config=Config(signature_version="s3v4"),
    )
```

The `or None` pattern is critical — if `AWS_ACCESS_KEY_ID` is an empty string, boto3 treats it as an explicit (invalid) credential instead of falling back to the ECS task role. Passing `None` explicitly tells boto3 to skip that credential source and check the next one in the chain.

`SQS_REGION` is a separate variable from `AWS_REGION` because in this project the SQS queue is in `eu-west-1` while the primary region (ECS, RDS, ECR, S3) is `eu-north-1`. SES is also in `eu-west-1` — certain AWS services (SES, ACM for CloudFront) have limited regional availability, so it's common to have multi-region setups.

```python
def _publish(message: dict) -> str:
    response = _sqs_client().send_message(
        QueueUrl=settings.SQS_QUEUE_URL,
        MessageBody=json.dumps(message),
        MessageGroupId="notifications",
        MessageDeduplicationId=str(uuid.uuid4()),
    )
    return response["MessageId"]

async def publish_task_assigned(
    task_id: str,
    task_title: str,
    project_name: str,
    assignee_email: str,
    assignee_name: str,
    assigner_name: str,
) -> str:
    message = {
        "event": "task.assigned",
        "task_id": task_id,
        "task_title": task_title,
        "project_name": project_name,
        "assignee_email": assignee_email,
        "assignee_name": assignee_name,
        "assigner_name": assigner_name,
    }
    return await asyncio.to_thread(_publish, message)
```

`boto3` calls are synchronous (blocking I/O). We run them with `asyncio.to_thread` so they execute in a thread pool and don't block the FastAPI event loop — the same pattern used in `app/services/s3.py`.

#### Triggering from the task endpoint

In `app/api/v1/endpoints/tasks.py`, the `PATCH /tasks/{task_id}` endpoint:

```python
previous_assignee_id = t.assignee_id
updated = await crud.task.update(db, db_obj=t, obj_in=task_in)
full = await crud.task.get_with_relations(db, updated.id)

assignee_changed = (
    task_in.assignee_id is not None
    and task_in.assignee_id != previous_assignee_id
)

if assignee_changed and full.assignee:
    try:
        await sqs.publish_task_assigned(
            task_id=str(full.id),
            task_title=full.title,
            project_name=full.project.name,
            assignee_email=full.assignee.email,
            assignee_name=full.assignee.full_name or full.assignee.username,
            assigner_name=current_user.full_name or current_user.username,
        )
    except Exception as e:
        log.error("Failed to publish task.assigned to SQS: %s", e)
```

Key design decisions:
- Check `previous_assignee_id` before update to detect an actual change, not just re-assignment to the same user.
- Wrap in `try/except` — SQS publish failure does **not** fail the HTTP request. The task was updated successfully; a missing notification is far better than a failed update from the client's perspective.
- `full.project.name` requires `project` to be loaded. The `_base_query()` in `app/crud/task.py` uses `selectinload(Task.project)` to ensure this is always available.

#### The worker process

`worker/main.py` runs as a separate process — it has its own lifecycle, separate from the API container.

```python
def poll_forever() -> None:
    sqs = _sqs_client()
    log.info("Worker started — polling queue: %s", settings.SQS_QUEUE_URL)

    while True:
        try:
            response = sqs.receive_message(
                QueueUrl=settings.SQS_QUEUE_URL,
                MaxNumberOfMessages=10,   # batch up to 10 messages per poll
                WaitTimeSeconds=20,       # long polling
                VisibilityTimeout=30,     # hide from other consumers while processing
            )

            for msg in response.get("Messages", []):
                receipt_handle = msg["ReceiptHandle"]
                try:
                    body = json.loads(msg["Body"])
                    handle_message(body)
                    sqs.delete_message(
                        QueueUrl=settings.SQS_QUEUE_URL,
                        ReceiptHandle=receipt_handle,
                    )
                except Exception as e:
                    log.error("Failed to process message: %s", e, exc_info=True)
                    # Don't delete — SQS re-delivers after VisibilityTimeout
                    # After MaxReceiveCount retries → moves to DLQ

        except ClientError as e:
            log.error("SQS error: %s — retrying in 5s", e)
            time.sleep(5)
        except KeyboardInterrupt:
            break
```

The `delete_message` call happens **after** `handle_message` succeeds. This is the at-least-once processing guarantee: if the worker crashes after processing but before deleting, SQS re-delivers the message and the email is sent twice. For notification emails this is acceptable — far better than losing the notification entirely.

#### Worker as a Docker service

The worker uses the **same Docker image** as the API. The image contains both the `app/` package and the `worker/` package. The difference is only in the startup command:

`docker-compose.yml`:
```yaml
worker:
  build: .
  restart: unless-stopped
  env_file: .env
  command: python -m worker.main
  depends_on:
    migrate:
      condition: service_completed_successfully
```

In ECS, you create a **separate ECS service** with the same task definition image URI, but override the command to `["python", "-m", "worker.main"]`. This means:
- One ECR image, two ECS services (API + worker)
- When you push a new image and force-deploy, both services update simultaneously
- The worker can be scaled independently (more worker containers = higher message throughput)
- The worker can be restarted without affecting the API

### IAM permissions required

The ECS task role needs these SQS permissions:

```json
{
  "Effect": "Allow",
  "Action": [
    "sqs:SendMessage",
    "sqs:ReceiveMessage",
    "sqs:DeleteMessage",
    "sqs:GetQueueAttributes"
  ],
  "Resource": "arn:aws:sqs:eu-west-1:YOUR_ACCOUNT_ID:taskmanager-notifications.fifo"
}
```

`SendMessage` — used by the API to publish messages.
`ReceiveMessage` + `DeleteMessage` — used by the worker to consume messages.
`GetQueueAttributes` — used by boto3 internally to validate the queue before operations.

The API task role and worker task role can be the same role if both run under the same task definition. If they're separate task definitions with separate task roles, scope each role to only what that service needs:
- API task role: `sqs:SendMessage` only
- Worker task role: `sqs:ReceiveMessage`, `sqs:DeleteMessage`, `sqs:GetQueueAttributes`

### Environment variables

```bash
SQS_QUEUE_URL=https://sqs.eu-west-1.amazonaws.com/YOUR_ACCOUNT_ID/taskmanager-notifications.fifo
SQS_REGION=eu-west-1
```

`SQS_QUEUE_URL` is the full HTTPS URL of the queue, visible in the SQS console under the queue's details. It includes your account ID and region — both are needed for boto3 to route requests correctly.

In production, store `SQS_QUEUE_URL` in AWS Secrets Manager (or as a plain environment variable in the ECS task definition — it's not a secret, just configuration). The region and URL contain no credentials.

### Pricing

SQS pricing (as of 2025):
```
Standard queue: first 1 million requests/month free
                $0.40 per million requests after that

FIFO queue:     first 1 million requests/month free
                $0.50 per million requests after that
```

Each `send_message`, `receive_message`, or `delete_message` call counts as one request. Long polling counts as one request regardless of how long it waits.

For this application at low traffic: **effectively free** (well within the 1M free tier).

### Common problems

**`QueueDoesNotExist`**
The queue URL is wrong or the queue was created in a different region than `SQS_REGION`. FIFO queues must have names ending in `.fifo` — if you accidentally created `taskmanager-notifications` without `.fifo`, it's a Standard queue and the URL will differ.

**`AccessDenied`**
The IAM role does not have the required action. Check that:
1. The ECS task role (not execution role) has the SQS policy attached.
2. The policy ARN uses the correct region (`eu-west-1`, not `eu-north-1`).
3. The SQS queue ARN in the policy matches the actual queue ARN exactly (region and account ID).

**Wrong region error — `AWS_REGION` vs `SQS_REGION`**
If you use `AWS_REGION` for both SQS and S3, and your SQS queue is in a different region, boto3 will call the wrong SQS endpoint and get `QueueDoesNotExist`. Always use a dedicated `SQS_REGION` variable when the queue region differs from the main region.

**Messages not being deleted — piling up in queue**
If the worker is processing messages but not deleting them, check:
- `receipt_handle` is from the most recent receive call — handles expire when visibility timeout expires and the message becomes visible again. If your code receives, processes slowly, and by the time it tries to delete the handle has expired, SQS returns `ReceiptHandleIsInvalid`. Increase `VisibilityTimeout` in `receive_message`.

**Messages going to DLQ immediately**
`MaxReceiveCount: 3` means three failures before DLQ. If you see messages in the DLQ shortly after sending, the worker is failing to process them. Check worker logs — the `log.error("Failed to process message: %s", e, exc_info=True)` line will print the full traceback.

---

## 14. SES — Simple Email Service

### What is SES?

Amazon SES (Simple Email Service) is a transactional email API. You call it with a recipient address, subject, and HTML/text body, and SES handles the actual email delivery — SMTP negotiation, deliverability reputation, bounce handling.

**Why SES instead of SMTP directly?**

Self-hosted SMTP (or a random SMTP relay) has major deliverability problems: IP reputation, SPF/DKIM configuration, and managing bounces/complaints are non-trivial. SES manages all of this. AWS maintains dedicated sending IP pools with high reputation, and SES handles the plumbing of SPF, DKIM, and DMARC when you verify your domain.

**Why not a third-party email service (SendGrid, Mailgun, Postmark)?**

For a project already running on AWS, SES is simpler (one IAM policy, no API key from a separate vendor) and cheaper — SES charges $0.10 per 1,000 emails vs SendGrid's $14.95/month for 50,000 emails. The trade-off is that SES requires more AWS-specific setup (domain verification, sandbox exit request).

### Sandbox mode

Every new SES account starts in **sandbox mode**:
- You can only send to **verified email addresses or domains**
- You cannot send to arbitrary recipients
- Sending limits are low (200 emails/day, 1/second)

This is a spam-prevention measure by AWS. To send to unverified addresses (i.e., real users), you must request **production access** via the SES console:

SES Console → **Account dashboard** → **Request production access**

Fill in:
- Mail type: Transactional
- Website URL: your app URL
- Use case description: describe what emails you send and why users expect them
- Estimated volume: realistic numbers

AWS reviews within 24 hours. Until approved, the smoke test works because `duhanov2003@gmail.com` is a verified address — but real users cannot receive emails.

### Domain verification and DKIM

To send from `noreply@expence-tracker.club`, SES must verify ownership of the domain. This involves adding DNS records at your registrar.

SES Console → **Verified identities** → **Create identity** → **Domain** → enter `expence-tracker.club`

SES generates **3 CNAME records** for DKIM (DomainKeys Identified Mail). Add these at your domain registrar (e.g., Cloudflare):

```
Type: CNAME
Name: xxxxxxxxxxxxx._domainkey.expence-tracker.club
Value: xxxxxxxxxxxxx.dkim.amazonses.com
```

(Three such records, with different random prefixes.)

DKIM allows receiving mail servers to verify that the email actually came from `expence-tracker.club` and hasn't been tampered with. Without DKIM, emails are more likely to land in spam.

After adding the records, DNS propagation takes minutes to hours. SES console shows "Verified" when complete.

**What about SPF?**

SES automatically publishes SPF records for its sending IPs when DKIM is configured. You don't need to add an SPF record manually for SES-sent mail — SES signs with DKIM and that's sufficient for major email providers.

### How it's implemented in this project

#### `app/services/ses.py`

```python
@lru_cache(maxsize=1)
def _ses_client():
    return boto3.client(
        "ses",
        region_name=settings.SES_REGION,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID or None,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY or None,
        config=Config(signature_version="s3v4"),
    )

def send_task_assigned_email(
    assignee_email: str,
    assignee_name: str,
    assigner_name: str,
    task_title: str,
    project_name: str,
    task_id: str,
) -> str:
    html_body = f"""
    <html><body>
    <h2>You've been assigned a task</h2>
    <p>Hi {assignee_name},</p>
    <p><strong>{assigner_name}</strong> assigned you a task in project
    <strong>{project_name}</strong>:</p>
    <blockquote><strong>{task_title}</strong></blockquote>
    <p>Log in to view the task details.</p>
    </body></html>
    """
    text_body = (
        f"Hi {assignee_name},\n\n"
        f"{assigner_name} assigned you a task in {project_name}:\n"
        f"  {task_title}\n\n"
        f"Log in to view the task details."
    )
    response = _ses_client().send_email(
        Source=settings.SES_FROM_EMAIL,
        Destination={"ToAddresses": [assignee_email]},
        Message={
            "Subject": {"Data": f"Task assigned: {task_title}"},
            "Body": {
                "Text": {"Data": text_body},
                "Html": {"Data": html_body},
            },
        },
    )
    return response["MessageId"]
```

`send_email` is a synchronous boto3 call. It's called from `worker/main.py` which is a plain synchronous process (no async event loop), so `asyncio.to_thread` is not needed here. The worker's `handle_message` function calls `send_task_assigned_email` directly.

Both HTML and plain text bodies are provided — email clients that can't render HTML fall back to the plain text version.

#### The full flow: API → SQS → Worker → SES

1. `PATCH /tasks/{task_id}` detects assignee change
2. API calls `await sqs.publish_task_assigned(...)` → message written to SQS FIFO queue
3. API returns HTTP 200 to the client immediately
4. Worker's `poll_forever()` loop receives the message (within 0–20 seconds due to long polling)
5. Worker calls `handle_message(body)` → `send_task_assigned_email(...)` → SES API call
6. SES delivers email to the assignee's inbox
7. Worker calls `sqs.delete_message()` to remove the processed message

Steps 4–7 happen completely asynchronously — the API client has already received its response before the email is sent.

#### Why SES is synchronous but SQS publish is async

In `app/services/sqs.py`, `_publish` is wrapped with `asyncio.to_thread` because it's called from an async FastAPI endpoint (which runs on an event loop). Blocking the event loop with a boto3 call would prevent other requests from being handled.

In `worker/main.py`, `send_task_assigned_email` is called directly (no `asyncio.to_thread`) because the worker is a plain synchronous process — there's no event loop to block.

### IAM permissions required

The ECS task role for the **worker** service needs:

```json
{
  "Effect": "Allow",
  "Action": [
    "ses:SendEmail",
    "ses:SendRawEmail"
  ],
  "Resource": "*"
}
```

`ses:SendRawEmail` is required even when using `send_email` — the SES API internally converts it to raw email format and the permission check happens at the raw level.

The `Resource: "*"` is standard for SES — SES doesn't support resource-level restrictions on `SendEmail`. You can narrow it with conditions like `ses:FromAddress` if needed:

```json
{
  "Condition": {
    "StringEquals": {
      "ses:FromAddress": "noreply@expence-tracker.club"
    }
  }
}
```

### Environment variables

```bash
SES_REGION=eu-west-1
SES_FROM_EMAIL=noreply@expence-tracker.club
```

`SES_FROM_EMAIL` must match a verified identity in SES — either the exact address or its domain must be verified. Since `expence-tracker.club` is verified as a domain, any `@expence-tracker.club` address works as the sender.

`SES_REGION` is the region where you verified the domain and where SES calls are made. SES identities are regional — a domain verified in `eu-west-1` cannot be used to send email via the `eu-north-1` SES endpoint.

### Bounces and complaints

In production, SES will encounter bounced emails (address doesn't exist) and complaints (recipient marks as spam). AWS monitors your bounce rate and complaint rate — if they exceed thresholds (bounce >10%, complaint >0.1%), AWS can pause your sending.

Best practices:
- Set up SES notification topics (SNS) to receive bounce and complaint events
- Remove bounced addresses from your mailing list immediately
- Honor unsubscribe requests from complaints

For this project (internal task notifications to registered users), bounces and complaints are unlikely — users registered with their own email addresses. But for any future marketing or broadcast emails, handling bounces is essential.

### Pricing

SES pricing (as of 2025):
```
$0.10 per 1,000 emails sent
$0.12 per GB of email attachments
Data transfer: standard EC2/ECS outbound rates
```

For notification emails from ECS (within AWS): **no data transfer cost** — traffic between AWS services in the same region is free. SES is in `eu-west-1` and so is the worker, so no cross-region transfer cost either.

At 1,000 task assignment notifications per month: **$0.10/month**.

The free tier for SES applies only to emails sent from EC2/ECS: **62,000 emails/month free** when sent from within AWS. This means for typical application usage, SES email costs are effectively zero.

### Common problems

**`MessageRejected: Email address is not verified`**
The recipient's email is not verified, and the account is still in sandbox mode. Either verify the recipient address in SES console, or request production access to send to unverified addresses.

**`SignatureDoesNotMatch` when calling SES**
Same root cause as S3: wrong region. SES is in `eu-west-1` — if `SES_REGION` is wrong or unset, boto3 calls the wrong regional endpoint and the signature doesn't match.

**Email delivered but goes to spam**
DKIM is not set up correctly. Check SES console → Verified identities → your domain → DKIM status. If "Pending", the CNAME records haven't propagated yet. If "Failed", the records are wrong — re-copy them from the SES console exactly.

**`NoCredentialsError` in production**
The worker ECS service task role doesn't have SES permissions, or the task role is not attached to the worker task definition. Verify in ECS console: task definition → task role. It must be the **task role**, not the execution role.

**Worker processes message but email not received**
Check the SES sending statistics (SES console → Sending statistics). If the send count is increasing but emails aren't arriving, the emails are delivered to a spam folder. If send count is not increasing, the worker is failing before the SES call — check CloudWatch logs for the worker service.

---

## 15. ElastiCache — Redis

### What is ElastiCache?

Amazon ElastiCache is a fully managed in-memory data store service. It provisions and maintains Redis (or Memcached) clusters without you having to manage servers, patching, or replication. You get a Redis endpoint and use it exactly like any Redis instance.

**Why in-memory instead of PostgreSQL for this data?**

PostgreSQL is durable and consistent — every write goes to disk, every read reflects the latest committed data. That's exactly what you want for tasks, projects, and users. But some data doesn't need durability:

- A cache entry for a project list that expires in 30 seconds doesn't need to survive a server restart
- A refresh token identifier that lives for 7 days needs fast lookup on every token refresh, but losing it on a Redis restart just means users re-login — acceptable

For these use cases, a disk-based database is overpowered. Redis holds everything in RAM, making reads and writes typically 1–2 ms regardless of dataset size (within memory limits). No parsing SQL, no disk I/O, no connection pooling overhead.

### ElastiCache Serverless vs traditional clusters

ElastiCache offers two deployment models:

**Traditional cluster** (what most documentation describes):
- You choose a node type (`cache.t3.micro`, `cache.r7g.large`, etc.)
- You pay per hour whether you use it or not
- You configure number of shards and replicas manually
- `cache.t3.micro` ≈ $12/month, always running

**ElastiCache Serverless** (what this project uses):
- No node type to choose — capacity scales automatically
- You pay only for data stored and compute consumed
- Minimum cost ≈ $90/month (the serverless floor) — actually more expensive at very low usage than a `t3.micro`
- No infrastructure to manage — create and use

For a learning project, Serverless is simpler to set up. For production with steady traffic, a traditional cluster with a replica is more cost-effective and predictable.

**Important limitation discovered**: ElastiCache Serverless does not support:
- `EVAL` / Lua scripts — cannot execute arbitrary Lua on the server
- `KEYS` pattern matching — must use `SCAN` instead
- `MULTI/EXEC` transactions across keys in different hash slots

These restrictions exist because ElastiCache Serverless is cluster-backed internally, and these commands don't work safely in a cluster. The code must be written defensively around these limitations.

### What Redis is used for in this project

#### 1. Refresh token revocation

The core problem with stateless JWTs: once issued, you cannot invalidate them. If a user logs out, their refresh token is still cryptographically valid until it expires (7 days). Anyone who obtained that token (e.g., via XSS, session hijacking) could keep generating new access tokens for 7 days.

Redis solves this by making refresh tokens stateful on the server side — while keeping access tokens stateless (30 minutes is an acceptable window to not check Redis on every request).

**How it works:**

Every refresh token contains a `jti` (JWT ID) claim — a UUID generated at login time:

```python
payload = {
    "sub": str(user_id),
    "type": "refresh",
    "exp": expire,
    "jti": str(uuid.uuid4()),   # unique identifier for this token
}
```

On **login**: the `jti` is stored in Redis with a TTL equal to the token's remaining lifetime:
```
Key:   refresh_jti:{jti}
Value: user_id
TTL:   604800 seconds (7 days)
```

On **refresh**: check if the `jti` exists in Redis before issuing new tokens. If it's missing, the token was revoked — return 401. If it exists, delete the old `jti` and store a new one (token rotation — every refresh cycle produces a new JTI, so a stolen refresh token can only be used once before the legitimate user rotates it away):

```python
async def rotate_refresh_jti(old_jti: str, new_jti: str, user_id: str) -> bool:
    client = get_client()
    old_key = f"refresh_jti:{old_jti}"
    if not await client.exists(old_key):
        return False          # revoked or expired
    await client.delete(old_key)
    await client.setex(f"refresh_jti:{new_jti}", REFRESH_TTL, user_id)
    return True
```

On **logout**: delete the `jti` from Redis. The token is immediately dead — any future refresh attempt returns 401:

```python
async def revoke_refresh_jti(jti: str) -> None:
    await get_client().delete(f"refresh_jti:{jti}")
```

This gives you a `POST /auth/logout` endpoint that actually works — something that's impossible with pure stateless JWTs.

**Why not check Redis on every access token request?**

Access tokens are short-lived (30 minutes). Checking Redis on every authenticated API request would add a Redis round-trip to every single request — typically 1–2 ms, but it's latency added to the critical path. The 30-minute window is an accepted trade-off: after logout, existing access tokens still work for up to 30 minutes. Shorten `ACCESS_TOKEN_EXPIRE_MINUTES` if tighter revocation is needed.

#### 2. Response caching

`GET /projects/` queries the database, joins membership tables, paginates results, and serializes the response. For a user with many projects, this query runs on every page load. If the same user refreshes the page 10 times in 30 seconds, that's 10 identical database queries.

Redis caches the serialized response per user per page:

```
Key:   cache:projects:{user_id}:{skip}:{limit}
Value: JSON-serialized PaginatedResponse
TTL:   30 seconds
```

Read path:
```python
cached = await redis_client.cache_get(cache_key)
if cached is not None:
    return cached          # served from Redis, no DB query

items, total = await crud.project.get_for_user(db, ...)
result = PaginatedResponse(items=items, total=total, ...)
await redis_client.cache_set(cache_key, result.model_dump())
return result
```

Write invalidation — any mutation (create, update, delete project, add member) invalidates all cached pages for that user:

```python
await redis_client.cache_invalidate(f"cache:projects:{user_id}:*")
```

`SCAN` is used instead of `KEYS` because ElastiCache Serverless (cluster-backed) does not support `KEYS`. `SCAN` iterates the keyspace incrementally and is safe in all Redis deployment modes:

```python
async def cache_invalidate(pattern: str) -> None:
    client = get_client()
    cursor = 0
    to_delete = []
    while True:
        cursor, keys = await client.scan(cursor, match=pattern, count=100)
        to_delete.extend(keys)
        if cursor == 0:
            break
    if to_delete:
        await client.delete(*to_delete)
```

### How it's implemented in this project

#### `app/services/redis_client.py`

```python
def _get_pool() -> aioredis.ConnectionPool:
    global _pool
    if _pool is None:
        _pool = aioredis.ConnectionPool.from_url(
            settings.REDIS_URL,
            decode_responses=True,
            max_connections=20,
        )
    return _pool

def get_client() -> aioredis.Redis:
    return aioredis.Redis(connection_pool=_get_pool())
```

`decode_responses=True` tells redis-py to decode byte responses to strings automatically — without it, every value would be `bytes` and you'd need to call `.decode()` everywhere.

`max_connections=20` caps the pool size. Each ECS task (0.25 vCPU) handles concurrent async requests but they all share one connection pool. 20 connections is well above what a single Fargate task needs.

The pool is created lazily on first use (`global _pool`, initialized to `None`). This avoids connecting to Redis during import — important because the module is imported even before the application has read environment variables in some startup sequences.

#### `REDIS_URL` format

Local development (Docker Compose, no TLS):
```
REDIS_URL=redis://redis:6379/0
```

Production (ElastiCache Serverless, TLS required):
```
REDIS_URL=rediss://taskmanager-redis-wfjeua.serverless.euw1.cache.amazonaws.com:6379/0
```

The scheme difference:
- `redis://` — plain TCP, no encryption
- `rediss://` — TLS, required by ElastiCache Serverless

The `/0` at the end is the Redis database index. Redis supports databases 0–15 by default (though ElastiCache only supports database 0 in cluster mode). Using `/0` explicitly avoids ambiguity.

#### `app/core/security.py` — JTI in refresh tokens

```python
def _create_token(subject, token_type, expires_delta, jti=None):
    payload = {
        "sub": str(subject),
        "type": token_type,
        "exp": datetime.now(timezone.utc) + expires_delta,
    }
    if jti is not None:
        payload["jti"] = jti
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)

def create_refresh_token(user_id, jti: str) -> str:
    return _create_token(
        subject=user_id,
        token_type="refresh",
        expires_delta=timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        jti=jti,
    )
```

The `jti` is generated in the auth endpoint (not in `security.py`) because it also needs to be stored in Redis at the same time — keeping the generation and storage co-located makes the flow obvious.

#### Auth endpoints

```python
@router.post("/login")
async def login(form_data, db):
    user = await crud.user.authenticate(...)
    jti = str(uuid.uuid4())
    await redis_client.store_refresh_jti(jti, str(user.id))
    return Token(
        access_token=create_access_token(user.id),
        refresh_token=create_refresh_token(user.id, jti=jti),
    )

@router.post("/refresh")
async def refresh_token(body, db):
    payload = decode_token(body.refresh_token)
    old_jti = payload.get("jti")
    user_id = payload.get("sub")
    # ...validate user...
    new_jti = str(uuid.uuid4())
    rotated = await redis_client.rotate_refresh_jti(old_jti, new_jti, user_id)
    if not rotated:
        raise HTTPException(401, "Invalid refresh token")
    return Token(
        access_token=create_access_token(user.id),
        refresh_token=create_refresh_token(user.id, jti=new_jti),
    )

@router.post("/logout", status_code=204)
async def logout(body):
    try:
        payload = decode_token(body.refresh_token)
        jti = payload.get("jti")
        if jti:
            await redis_client.revoke_refresh_jti(jti)
    except JWTError:
        pass  # invalid token — nothing to revoke
```

Logout catches `JWTError` silently — if the client sends a garbage token to `/logout`, it should still return 204. The goal of logout is to end the session; if the token is already invalid, the session is already ended.

### AWS setup

#### Step 1 — Create a subnet group

ElastiCache must be placed in subnets within your VPC. Create a subnet group pointing at the private subnets (same ones as RDS):

ElastiCache Console → **Subnet groups** → **Create subnet group**:
```
Name:    taskmanager-redis-subnet-group
VPC:     taskmanager-vpc
Subnets: private subnets only (e.g. private1-eu-west-1a, private2-eu-west-1b)
```

Private subnets only — Redis must not have a public endpoint. All access goes through the ECS security group rule.

#### Step 2 — Create the Redis security group

EC2 Console → **Security Groups** → **Create security group**:
```
Name:        taskmanager-redis-sg
VPC:         taskmanager-vpc

Inbound rules:
  Type:     Custom TCP
  Port:     6379
  Source:   [ECS service security group ID — sg-xxx]

Outbound: leave default (allow all)
```

The inbound source is the ECS security group, not an IP range. This means only containers running with that security group can reach Redis — nothing from the internet, nothing from other services in the VPC, only your ECS tasks.

**Common mistake**: attaching the wrong security group. The source must be the security group of the **ECS tasks** (the one attached to the ECS service's network configuration), not the ALB security group (which is on port 80/443) and not the default VPC security group.

#### Step 3 — Create ElastiCache Serverless

ElastiCache Console → **Serverless caches** → **Create serverless cache**:
```
Engine:          Redis OSS
Name:            taskmanager-redis
Subnet group:    taskmanager-redis-subnet-group
Security groups: taskmanager-redis-sg  (remove the default one)
```

Encryption: Serverless always encrypts at rest and in transit — this is why `rediss://` is required.

The endpoint is shown once the cache is available (takes ~5 minutes):
```
taskmanager-redis-wfjeua.serverless.euw1.cache.amazonaws.com:6379
```

#### Step 4 — Add REDIS_URL to Secrets Manager

Update your existing secret:
```
REDIS_URL = rediss://taskmanager-redis-wfjeua.serverless.euw1.cache.amazonaws.com:6379/0
```

The full `rediss://` prefix is required. If you store just the hostname, `ConnectionPool.from_url()` raises `ValueError: Redis URL must specify one of the following schemes`.

#### Step 5 — Update ECS task definition

Add `REDIS_URL` as a secret (ValueFrom) in both the API and worker task definitions:
```
Name:      REDIS_URL
ValueFrom: arn:aws:secretsmanager:REGION:ACCOUNT:secret:NAME:REDIS_URL::
```

Create new task definition revisions and force-deploy both services.

### IAM permissions required

ElastiCache does not use IAM for data-plane access (unlike S3 or SQS). Authentication is handled at the network level — security groups control who can connect to the Redis port. No IAM policy is needed for the ECS task role to use Redis.

If you enable **Redis AUTH** (password authentication) or **IAM authentication** on ElastiCache, you would need additional configuration in the connection URL and possibly IAM policies. For this project, network-level security (security groups) is sufficient.

### Environment variables

```bash
REDIS_URL=rediss://taskmanager-redis-wfjeua.serverless.euw1.cache.amazonaws.com:6379/0
```

Only one variable needed. The region is embedded in the hostname. No credentials in the URL — access is controlled entirely by the security group.

### Pricing

ElastiCache Serverless pricing (as of 2025):
```
Data storage:     $0.125 per GB-hour
ECPU (compute):   $0.0034 per ECPU-hour
Minimum cost:     ~$90/month (serverless floor at minimal usage)
```

ElastiCache Serverless has a higher floor cost than a traditional node:
```
cache.t3.micro (traditional):  ~$12/month
ElastiCache Serverless:        ~$90/month minimum
```

For a production application with steady load, a traditional `cache.r7g.large` with one replica is more economical. Use Serverless when you want zero operational overhead and your organization has budget headroom, or for development/staging where you want the cache to truly scale to zero when idle.

### Common problems

**`ValueError: Redis URL must specify one of the following schemes`**
The `REDIS_URL` environment variable is empty, missing the scheme, or set to just the hostname. The full URL including `rediss://` and `/0` is required. Check the ECS task definition — is `REDIS_URL` listed in the secrets/environment section? If missing, the app falls back to the default `redis://redis:6379/0` which resolves to nothing in ECS.

**`504 Gateway Timeout` on login after adding Redis**
The ECS container is trying to connect to Redis but the connection times out. Check in order:
1. **Security group on ElastiCache** — is `taskmanager-redis-sg` attached to the cache? (Not the default SG, not the ALB SG)
2. **Inbound rule source** — is the source the ECS task security group (not ALB, not 0.0.0.0/0)?
3. **Same VPC** — ElastiCache and ECS must be in the same VPC. Verify the VPC IDs match.
4. **NACLs** — the default NACL allows all traffic. If you have a custom NACL on the private subnets, verify it allows TCP 6379 inbound and ephemeral ports outbound.

**`NOSCRIPT No matching script`** or **`ERR unknown command 'EVAL'`**
ElastiCache Serverless does not support Lua scripting (`EVAL`). Any code using `client.eval(...)` must be rewritten as separate commands. The token rotation was originally implemented as a Lua script and had to be replaced with two sequential `await` calls.

**`KEYS` command hangs or returns empty**
ElastiCache Serverless is cluster-backed and does not support `KEYS`. Use `SCAN` instead:
```python
cursor = 0
keys = []
while True:
    cursor, batch = await client.scan(cursor, match=pattern, count=100)
    keys.extend(batch)
    if cursor == 0:
        break
```

**`CROSSSLOT Keys in request don't hash to the same slot`**
A `MULTI/EXEC` pipeline (transaction) was used with two keys that landed in different hash slots. In cluster mode, transactions can only span keys in the same slot. Fix: use separate `await` calls instead of `client.pipeline()`, or use hash tags `{tag}` in key names to force the same slot.

**Token rotation returns 401 immediately after login**
The `jti` stored in Redis during login uses the correct key prefix, but the token's `jti` claim is missing or different. Verify `create_refresh_token` includes `jti=jti` in the payload and that `decode_token` returns a payload with a `"jti"` key. Check the raw token by decoding it at jwt.io.

**Logout returns 204 but old token still works**
The logout endpoint catches all exceptions silently (to avoid leaking errors). If Redis is unreachable during logout, the JTI is not deleted but the client gets a 204. Check that Redis connectivity is healthy when testing logout. Also verify the token being sent to `/logout` is the refresh token (not the access token).

---

## 16. CloudWatch — Monitoring and Logging <a name="cloudwatch"></a>

### What is CloudWatch?

CloudWatch is AWS's unified observability service. It collects, stores, and visualises two fundamentally different types of data:

- **CloudWatch Logs** — raw log events: text records emitted by your application, ECS, Lambda, or any AWS service. Searchable, filterable, and queryable with a SQL-like language (Logs Insights).
- **CloudWatch Metrics** — numeric time-series data: counts, latencies, error rates. Aggregated, graphable on dashboards, and actionable through Alarms.

The distinction matters. Logs answer "what happened?". Metrics answer "how often does X happen, and is it getting worse?". Both are needed for a production system.

### What CloudWatch does automatically (the ECS awslogs driver)

When an ECS task definition includes the `awslogs` log driver, the ECS agent captures everything your container writes to stdout and stderr and ships it to CloudWatch Logs automatically — no application code involved.

```json
"logConfiguration": {
  "logDriver": "awslogs",
  "options": {
    "awslogs-group": "/ecs/taskmanager",
    "awslogs-region": "eu-west-1",
    "awslogs-stream-prefix": "ecs"
  }
}
```

This creates a log group (`/ecs/taskmanager`) and a stream per task instance (`ecs/api/{task-id}`). You can view these in the ECS console directly — it queries CloudWatch behind the scenes.

**This is why you see `/ecs/taskmanager` and `/ecs/taskmanager-worker` in CloudWatch before you write any application code.** The ECS agent created them from your `logConfiguration` block.

What the awslogs driver cannot do:
- Emit structured numeric metrics
- Create metric alarms (you can't alarm on "5xx count" if you only have raw log text)
- Organise logs per application concept rather than per ECS task ID

This is where application-level CloudWatch integration adds value.

### What this project adds on top

Two capabilities are implemented in `app/services/cloudwatch.py`:

**1. Custom metrics** — per-request counts, latencies, and error rates emitted to CloudWatch Metrics via `put_metric_data`. These are numeric time-series you can graph and alarm on.

**2. CloudWatchLogHandler** — a Python `logging.Handler` that buffers application log records and ships them to a dedicated CloudWatch Logs log group (`/taskmanager/app`), separate from the ECS-managed `/ecs/taskmanager` group. This gives you structured, application-organised logs independent of ECS task IDs.

Both are opt-in via the `CLOUDWATCH_ENABLED` environment variable — setting it to `false` (the default) makes both a no-op, so local development with Docker Compose never touches AWS.

### Region separation

This project uses two different regions for different AWS services:

- `AWS_REGION = eu-north-1` — ECS, ECR, RDS, S3
- `SQS_REGION = eu-west-1` — SQS queue
- `SES_REGION = eu-west-1` — SES email
- `CLOUDWATCH_REGION = eu-west-1` — CloudWatch Logs and Metrics

CloudWatch uses `eu-west-1` to keep it co-located with SQS and SES (which are already there) and to keep monitoring data in the same region as the majority of the application's event-driven components. The `CLOUDWATCH_REGION` variable is separate so it can be changed independently without affecting other services.

### `app/services/cloudwatch.py` — deep dive

#### Client creation

```python
@lru_cache(maxsize=1)
def _cw_client():
    return boto3.client(
        "cloudwatch",
        region_name=settings.CLOUDWATCH_REGION,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID or None,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY or None,
    )

@lru_cache(maxsize=1)
def _logs_client():
    return boto3.client(
        "logs",
        region_name=settings.CLOUDWATCH_REGION,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID or None,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY or None,
    )
```

Two separate clients — `cloudwatch` (metrics) and `logs` (log events) — because they are distinct AWS APIs under the CloudWatch umbrella. The same `or None` pattern used throughout the project: empty string credentials tell boto3 to fall back to the ECS task role in production, while explicit keys are used in local development.

`lru_cache(maxsize=1)` ensures each client is created exactly once and reused. boto3 clients are thread-safe and designed to be shared, so creating one per request would be wasteful.

#### Custom metrics — `put_metric()`

```python
async def put_metric(
    name: str,
    value: float = 1.0,
    unit: Unit = "Count",
    dimensions: dict[str, str] | None = None,
) -> None:
    if not settings.CLOUDWATCH_ENABLED:
        return
    await asyncio.to_thread(_put_metric, name, value, unit, dimensions or {})
```

```python
def _put_metric(name: str, value: float, unit: Unit, dimensions: dict[str, str]) -> None:
    _cw_client().put_metric_data(
        Namespace=settings.CLOUDWATCH_NAMESPACE,
        MetricData=[
            {
                "MetricName": name,
                "Value": value,
                "Unit": unit,
                "Dimensions": [{"Name": k, "Value": v} for k, v in dimensions.items()],
            }
        ],
    )
```

**Namespace** — a logical grouping for metrics. `TaskManager` keeps this project's metrics separate from other metrics in your AWS account. In CloudWatch console you'll find them under Custom namespaces → TaskManager.

**Dimensions** — key-value labels that slice a metric. `RequestCount` broken down by `{"Path": "/api/v1/tasks", "Method": "POST"}` is a different data series than `RequestCount` broken down by `{"Path": "/health", "Method": "GET"}`. This lets you build per-endpoint dashboards and alarms.

**`asyncio.to_thread`** — boto3 is synchronous (blocking I/O). Calling it directly inside an async FastAPI handler would block the event loop and prevent all other requests from being processed while the API call is in flight. `to_thread` runs the blocking call in a thread pool executor, freeing the event loop immediately.

**`CLOUDWATCH_ENABLED` guard** — the check happens before `to_thread` is even called. When disabled, `put_metric` is a pure no-op with no thread creation overhead.

#### CloudWatchLogHandler

A Python `logging.Handler` subclass that ships log records to CloudWatch Logs. Understanding why it works the way it does requires understanding two CloudWatch Logs constraints:

**Constraint 1 — events must be ordered by timestamp within a batch.** CloudWatch Logs rejects batches where events are not in ascending timestamp order. The handler sorts the buffer before each flush.

**Constraint 2 — sequence tokens.** Each log stream has a sequence token — a string that must be passed with every `put_log_events` call. The response contains the next sequence token. If you call `put_log_events` without a token (or with the wrong one), CloudWatch rejects it with `InvalidSequenceTokenException`. This is how CloudWatch enforces ordering across concurrent writers.

**Why this matters in ECS:** if you run 3 Fargate tasks and all three write to the same log stream, they will constantly produce incorrect sequence tokens (each gets a token, but only one's write succeeds before the others' tokens become stale). The solution is to give each container instance its own stream.

##### Stream naming

```python
date_str = datetime.utcnow().strftime("%Y/%m/%d")
stream_name = f"{settings.CLOUDWATCH_LOG_STREAM}/{socket.gethostname()}/{date_str}"
```

The stream name embeds two things:
- **hostname** — Fargate assigns each container a unique hostname. Multiple ECS tasks therefore write to separate streams, avoiding sequence token conflicts.
- **date** — a new stream is created each calendar day, keeping stream sizes manageable and making it easy to find logs for a specific day.

Result: a typical stream name looks like `api/36b506cf43a4/2026/04/19`.

##### Buffering and flushing

```python
def emit(self, record: logging.LogRecord) -> None:
    event = {
        "timestamp": int(record.created * 1000),  # CloudWatch expects milliseconds
        "message": self.format(record),
    }
    with self._lock:
        self._buffer.append(event)
        if len(self._buffer) >= self.MAX_BATCH_SIZE:
            self._flush_locked()
```

Records are buffered in-memory. `emit()` is called synchronously by Python's logging framework on every `log.info(...)` call — it must be fast. Adding to a list is O(1) and near-instant.

A daemon thread flushes the buffer every 5 seconds:

```python
def _flush_loop(self) -> None:
    while True:
        time.sleep(self.FLUSH_INTERVAL)
        self._flush()
```

**Why a daemon thread?** A daemon thread does not prevent the Python process from exiting. If the app receives SIGTERM (ECS sends SIGTERM before SIGKILL during deployments), the process can shut down cleanly without waiting for the flush thread to finish. The trade-off is that the last few seconds of logs may not be flushed. For longer-running applications, a non-daemon thread with explicit shutdown signalling would be more appropriate.

##### Sequence token recovery

```python
except ClientError as e:
    code = e.response["Error"]["Code"]
    if code in ("InvalidSequenceTokenException", "DataAlreadyAcceptedException"):
        self._sequence_token = e.response["Error"].get("expectedSequenceToken")
        self._buffer = batch + self._buffer
```

If the sequence token drifts (e.g., after a restart where the old token was lost), CloudWatch returns `InvalidSequenceTokenException` with the correct token in the error response. The handler recovers the token and re-queues the batch — no log events are lost.

`DataAlreadyAcceptedException` means the events were already written (a retry after a partial success). In this case we also update the token but discard the batch since the data is already there.

##### Log group and stream creation

```python
def _ensure_group_and_stream(self) -> None:
    client = _logs_client()
    for call, kwargs in [
        (client.create_log_group, {"logGroupName": self.log_group}),
        (client.create_log_stream, {"logGroupName": ..., "logStreamName": ...}),
    ]:
        try:
            call(**kwargs)
        except ClientError as e:
            if e.response["Error"]["Code"] != "ResourceAlreadyExistsException":
                raise
```

The handler creates the log group and stream on startup if they don't exist. `ResourceAlreadyExistsException` is silently ignored — this is the standard idempotent create pattern in AWS. No manual setup in the console is needed.

### Integration in `main.py`

#### Log handler setup (lifespan)

```python
def _setup_cloudwatch_logging() -> None:
    if not settings.CLOUDWATCH_ENABLED:
        return
    from app.services.cloudwatch import CloudWatchLogHandler

    date_str = datetime.utcnow().strftime("%Y/%m/%d")
    stream_name = f"{settings.CLOUDWATCH_LOG_STREAM}/{socket.gethostname()}/{date_str}"
    handler = CloudWatchLogHandler(
        log_group=settings.CLOUDWATCH_LOG_GROUP,
        stream_name=stream_name,
    )
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    logging.getLogger().addHandler(handler)
```

The handler is attached to the **root logger** (`logging.getLogger()` with no name). This means every logger in the application — FastAPI's internal loggers, SQLAlchemy, uvicorn, your own `log = logging.getLogger(__name__)` — will have their records shipped to CloudWatch. No per-module configuration needed.

The import is deferred (`from app.services.cloudwatch import ...` inside the function) to avoid importing boto3 at module load time when `CLOUDWATCH_ENABLED` is false.

#### Request metrics middleware

```python
@app.middleware("http")
async def cloudwatch_metrics_middleware(request: Request, call_next):
    start = time.monotonic()
    response = await call_next(request)
    if settings.CLOUDWATCH_ENABLED:
        from app.services.cloudwatch import put_metric

        latency_ms = (time.monotonic() - start) * 1000
        dims = {"Path": request.url.path, "Method": request.method}
        asyncio.create_task(put_metric("RequestCount", 1.0, "Count", dims))
        asyncio.create_task(put_metric("RequestLatency", latency_ms, "Milliseconds", dims))
        if response.status_code >= 500:
            asyncio.create_task(put_metric("ErrorCount", 1.0, "Count", dims))
    return response
```

**Why `asyncio.create_task` instead of `await`?** The middleware sits on the critical path of every HTTP request. `await put_metric(...)` would hold the response until the CloudWatch API call completes — adding 20–100ms to every request. `create_task` fires the coroutine in the background and returns immediately. The response is sent to the client while the metric is emitted asynchronously.

The trade-off: if the event loop shuts down before the task completes (e.g., during a rapid restart), a metric point may be lost. For observability data this is acceptable — individual data points are not critical.

**Three metrics per request:**
- `RequestCount` (Count) — total number of requests, sliced by path and method. Useful for traffic dashboards and detecting sudden drops in traffic (which may indicate a deployment issue or upstream routing problem).
- `RequestLatency` (Milliseconds) — response time per request. Use CloudWatch's p95/p99 statistics when graphing — average latency hides tail latency problems.
- `ErrorCount` (Count) — 5xx responses only. The ratio `ErrorCount / RequestCount` gives your error rate. Create an alarm on this to get notified when errors exceed a threshold.

### Metrics you can add

The `put_metric` function can be called anywhere in the application. Business metrics are more valuable for understanding application health than infrastructure metrics:

```python
# In task creation endpoint
await put_metric("TaskCreated", dimensions={"ProjectId": str(project.id)})

# In task assignment endpoint (after SQS publish succeeds)
await put_metric("TaskAssigned")

# In auth endpoint — detect brute force
await put_metric("LoginFailed", dimensions={"Reason": "invalid_password"})

# In the worker after SES send
put_metric_sync("WorkerEmailSent")  # sync version for the worker process
```

For the worker process (which is synchronous, not async), call `_put_metric` directly instead of `put_metric`:

```python
from app.services.cloudwatch import _put_metric
_put_metric("WorkerMessageProcessed", 1.0, "Count", {})
```

### AWS Console — where to see everything

**Logs:**
- CloudWatch console → **Log groups** → `/taskmanager/app`
- Expand the log group → click a stream (`api/hostname/date`) → see individual log events
- For cross-stream search: **Logs Insights** → select log group → run a query:
  ```sql
  fields @timestamp, @message
  | filter @message like /ERROR/
  | sort @timestamp desc
  | limit 50
  ```

**Metrics:**
- CloudWatch console → **Metrics** → **All metrics** → **Custom namespaces** → **TaskManager**
- Select metrics → **Graphed metrics** tab → change statistic to `Sum` for counts, `p95` for latency

**Alarms:**
- CloudWatch console → **Alarms** → **Create alarm**
- Select metric: `TaskManager / RequestCount` (by Path, Method dimensions)
- Set threshold: e.g., `ErrorCount > 10 for 5 consecutive minutes`
- Actions: send to an SNS topic which can email you, trigger a Lambda, or notify Slack via a webhook

### Setting up CloudWatch Alarms

Alarms are the most actionable part of CloudWatch. Without alarms, metrics are just graphs you check manually. With alarms, AWS notifies you the moment something goes wrong.

**Recommended alarms for this project:**

**High error rate:**
```
Metric:    TaskManager > ErrorCount
Statistic: Sum
Period:    5 minutes
Threshold: ErrorCount > 10
Alarm action: notify SNS topic → email
```

**High latency:**
```
Metric:    TaskManager > RequestLatency
Statistic: p95
Period:    5 minutes
Threshold: p95 > 2000 (ms)
Alarm action: notify SNS topic
```

**No traffic (app down):**
```
Metric:    TaskManager > RequestCount
Statistic: Sum
Period:    5 minutes
Threshold: RequestCount < 1
Treatment of missing data: breaching
Alarm action: notify SNS topic
```

"No traffic" alarms are set to treat missing data as breaching — if the metric stops being emitted entirely (app crashed), the alarm fires. Without this setting, CloudWatch treats missing data as OK, which defeats the purpose.

### AWS setup

#### Step 1 — Verify IAM permissions

The IAM user (local dev) or ECS task role (production) needs:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["cloudwatch:PutMetricData"],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogGroup",
        "logs:CreateLogStream",
        "logs:PutLogEvents",
        "logs:DescribeLogStreams"
      ],
      "Resource": "arn:aws:logs:*:*:log-group:/taskmanager/*"
    }
  ]
}
```

`cloudwatch:PutMetricData` does not support resource-level restrictions — `Resource: "*"` is required. The CloudWatch service validates metric data correctness but does not restrict which namespaces you can write to via resource policies.

The logs permissions are scoped to `/taskmanager/*` — only the specific log group hierarchy this application creates, not all log groups in the account.

**For admin IAM users:** `AdministratorAccess` already includes these permissions. No additional policy is needed.

**For non-admin IAM users or groups:** attach the above as an inline policy to the user or group.

**For ECS task role in production:** attach the above to `ECSTaskRole`. The ECS task role is the identity your application code uses — distinct from `ecsTaskExecutionRole` (which ECS infrastructure uses to pull images and read secrets).

#### Step 2 — Enable in `.env`

```bash
CLOUDWATCH_ENABLED=true
CLOUDWATCH_REGION=eu-west-1       # region where log group and metrics are created
CLOUDWATCH_NAMESPACE=TaskManager  # custom metrics namespace
CLOUDWATCH_LOG_GROUP=/taskmanager/app
CLOUDWATCH_LOG_STREAM=api         # prefix; hostname and date are appended at runtime
```

#### Step 3 — Verify in the console

After running `make up` and hitting a few endpoints:

1. **Log group created:** CloudWatch → Log groups → `/taskmanager/app` appears
2. **Log stream created:** expand the group → stream named `api/{hostname}/{date}`
3. **Log events flowing:** click the stream → see log records from uvicorn and the application
4. **Metrics appearing:** CloudWatch → Metrics → Custom namespaces → TaskManager → `RequestCount`, `RequestLatency`, `ErrorCount`

Metrics may take 1–2 minutes to appear after the first request — CloudWatch has ingestion latency before new metrics are visible in the console.

#### Step 4 — Enable on ECS (production)

For the ECS task definition, add `CLOUDWATCH_ENABLED` as an environment variable. Since it is not a secret (it's just configuration), it can be set directly in the task definition's `environment` array rather than via Secrets Manager:

```json
{
  "name": "CLOUDWATCH_ENABLED",
  "value": "true"
}
```

All other `CLOUDWATCH_*` variables can be added the same way — they contain no credentials. Only `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` need Secrets Manager (and in production ECS, those should be omitted entirely so the task role is used instead).

### IAM permissions required

| Action | Who needs it | Why |
|---|---|---|
| `cloudwatch:PutMetricData` | ECS task role (both API and worker) | Emit custom metrics |
| `logs:CreateLogGroup` | ECS task role | Create `/taskmanager/app` on first startup |
| `logs:CreateLogStream` | ECS task role | Create per-container stream on startup |
| `logs:PutLogEvents` | ECS task role | Flush buffered log records every 5 seconds |
| `logs:DescribeLogStreams` | ECS task role | (boto3 uses this internally when describing streams) |

The ECS **execution** role (`ecsTaskExecutionRole`) already has `logs:*` permission from the `AmazonECSTaskExecutionRolePolicy` managed policy — but that permission covers the `/ecs/*` log groups managed by the awslogs driver. Your application-level CloudWatch code runs as the **task** role, not the execution role, so separate permissions are needed.

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `CLOUDWATCH_ENABLED` | `false` | Feature flag — set to `true` in any environment with AWS credentials |
| `CLOUDWATCH_REGION` | `eu-west-1` | AWS region for both CloudWatch Metrics and Logs API calls |
| `CLOUDWATCH_NAMESPACE` | `TaskManager` | Custom metrics namespace visible in CloudWatch console |
| `CLOUDWATCH_LOG_GROUP` | `/taskmanager/app` | Log group created automatically on startup |
| `CLOUDWATCH_LOG_STREAM` | `api` | Prefix for log stream names (hostname + date appended at runtime) |

### Pricing

CloudWatch pricing (as of 2025, eu-west-1):

**Logs:**
```
Ingestion:     $0.57 per GB
Storage:       $0.03 per GB per month
Logs Insights: $0.0057 per GB scanned
```

**Metrics:**
```
Custom metrics: first 10 metrics free, then $0.30 per metric/month
API requests:   $0.01 per 1,000 PutMetricData calls
Alarms:         $0.10 per alarm/month (standard resolution)
```

For this application at low traffic:
```
Logs (50 MB/day ingestion × 30 days):    ~$0.86/month
Metrics (3 custom metrics):               ~$0
API calls (1000 requests/day):            ~$0.30/month
Alarms (3 alarms):                        ~$0.30/month

Total:                                    ~$1.50/month
```

The main cost driver is log ingestion. If your application is verbose (DEBUG level logging), logs cost increases significantly. Keep the log handler at INFO level in production:

```python
handler.setLevel(logging.INFO)
```

### Common problems

**Log group appears but no log events**

The handler attaches and creates the stream but the first flush hasn't happened yet — the flush thread sleeps 5 seconds between flushes. Wait a few seconds and refresh. If still empty after 30 seconds, check for `ClientError` in the local stdout logs (the flush thread catches exceptions but Python's default exception handler prints them to stderr).

**`AccessDenied` on `put_log_events`**

The IAM entity making the call lacks `logs:PutLogEvents` on the log group ARN. Check which IAM user or role is being used — run `aws sts get-caller-identity` with the credentials in `.env` to confirm the identity, then verify the policy attached to that identity includes `logs:PutLogEvents`.

**Metrics appear in CloudWatch but with wrong region**

`CLOUDWATCH_REGION` is different from where you're looking in the console. The region selector in the top-right of the AWS console must match `CLOUDWATCH_REGION`. If `CLOUDWATCH_REGION=eu-west-1`, switch the console to Ireland (eu-west-1).

**`InvalidSequenceTokenException` in logs repeatedly**

Multiple processes are writing to the same log stream. This happens if you run `make up` twice without `make down` between runs, and both instances start up with the same hostname (Docker assigns a new hostname each run, but if the container is rebuilt quickly the hostname may collide). In production on ECS this should not happen because each Fargate task has a unique hostname. Locally it's harmless — the handler recovers the correct token and re-queues the batch.

**No metrics after hitting endpoints**

1. Verify `CLOUDWATCH_ENABLED=true` in `.env`
2. Verify `CLOUDWATCH_REGION` matches the region you're checking in the console
3. CloudWatch has 1–2 minutes ingestion delay before new metrics appear
4. Hit at least one non-health endpoint — the middleware runs on all routes, but CloudWatch sometimes needs a few data points before the metric namespace appears in the console

**`ResourceNotFoundException` during log group creation**

`logs:CreateLogGroup` permission is missing. The handler raises this on startup, which causes `_setup_cloudwatch_logging()` to crash, which is caught by the lifespan (the app still starts but without CloudWatch logging). Check the IAM policy — the permission must be present even if the log group already exists (because the handler checks on every startup).

---

## How Everything Connects

Now that each service is understood individually, here's how they interact:

### Startup sequence

```
1. Developer pushes code to GitHub
2. (Future: GitHub Actions builds and pushes image to ECR)
3. ECS service detects new deployment / force-new-deployment triggered
4. ECS Fargate allocates compute resources
5. ECS execution role authenticates to ECR via IAM
6. ECS pulls Docker image from ECR
7. ECS reads secrets from Secrets Manager (execution role)
8. ECS starts container with injected env vars
9. Container runs startup:
   a. ensure_database_exists() — creates DB if missing
   b. alembic upgrade head — runs migrations
   c. init_db() — seeds superuser
   d. FastAPI starts serving on port 8000
10. ECS registers container IP with ALB target group
11. ALB health check calls /health — gets 200 OK
12. Target marked healthy — traffic starts flowing
```

### Request handling

```
1. DNS resolves api.expence-tracker.club → ALB IP
2. Client connects to ALB on 443 (HTTPS)
3. ALB terminates TLS using ACM certificate
4. ALB forwards HTTP request to healthy ECS task on port 8000
5. FastAPI processes request
6. SQLAlchemy connects to RDS via DATABASE_URL (from Secrets Manager)
7. Query executes, result returned
8. Response flows back through ALB to client
```

### Security at each layer

```
Internet → ALB:
  - Only ports 80 and 443 allowed (ALB security group)
  - HTTPS enforced by ACM certificate

ALB → ECS:
  - Only ECS security group allows traffic from ALB security group
  - Port 8000 only

ECS → RDS:
  - Only RDS security group allows traffic from ECS security group
  - Port 5432 only
  - Database credentials from Secrets Manager (never in code)

ECS → AWS services (ECR, Secrets Manager, CloudWatch):
  - IAM role-based authentication
  - No long-lived credentials in containers
```

### Cost breakdown (approximate, eu-north-1)

```
ECS Fargate — API (0.25 vCPU, 0.5 GB, 24/7):    ~$10/month
ECS Fargate — Worker (0.25 vCPU, 0.5 GB, 24/7): ~$10/month
RDS db.t3.micro (24/7):                          ~$15/month
ALB:                                              ~$18/month (LCU + hourly)
ECR storage (< 1GB):                             ~$0.10/month
Secrets Manager (1 secret):                      ~$0.40/month
CloudWatch Logs:                                 ~$0.50/month
S3 (< 1GB storage, low traffic):                 ~$0.10/month
SQS FIFO (< 1M requests/month):                  Free (free tier)
SES (< 62,000 emails/month from ECS):            Free (within-AWS free tier)
ElastiCache Serverless (minimal usage):          ~$90/month
  (or cache.t3.micro traditional node):          ~$12/month
Data transfer:                                   varies

Total (with Serverless):                         ~$145/month
Total (with cache.t3.micro):                     ~$67/month
```

To reduce costs for non-production:
- Stop RDS when not in use (saves ~$15/month but restarts after 7 days)
- Scale ECS to 0 tasks when not in use
- Use smaller RDS instance (db.t3.micro is already minimum)

---

## Deployment Checklist

Use this checklist when deploying a new application from scratch:

### One-time AWS account setup
- [ ] Enable MFA on root account
- [ ] Create admin IAM user, never use root again
- [ ] Enable MFA on admin IAM user
- [ ] Set up billing alarm ($10 threshold)
- [ ] Configure AWS CLI with admin user credentials

### Networking
- [ ] Create VPC with "VPC and more" wizard
  - [ ] CIDR: 10.0.0.0/16
  - [ ] 2 public subnets, 2 private subnets
  - [ ] 2 AZs
  - [ ] No NAT Gateway (add later for production)
- [ ] Note subnet IDs for later use

### Database
- [ ] Create DB subnet group (private subnets, 2 AZs)
- [ ] Create RDS PostgreSQL instance
  - [ ] Private subnets
  - [ ] Public access: No
  - [ ] New security group
- [ ] Note RDS endpoint

### Container registry
- [ ] Create ECR repository
- [ ] Authenticate Docker to ECR
- [ ] Build, tag, push Docker image

### Secrets
- [ ] Create secret in Secrets Manager with all env vars
- [ ] Note secret ARN

### ECS
- [ ] Create ECS cluster (Fargate)
- [ ] Create task definition
  - [ ] Correct image URI
  - [ ] CPU and memory
  - [ ] Port 8000 mapping
  - [ ] Env vars from Secrets Manager (ValueFrom)
  - [ ] CloudWatch log group
  - [ ] ecsTaskExecutionRole with ECR + Secrets Manager permissions
- [ ] Create ECS service
  - [ ] Public subnets (or private + NAT Gateway)
  - [ ] New security group (port 8000)
  - [ ] Assign public IP: enabled (if public subnets)

### Load balancer
- [ ] Create target group (IP type, port 8000, /health check)
- [ ] Create ALB (public subnets, internet-facing)
- [ ] ALB security group (ports 80 and 443)
- [ ] HTTP listener → forward to target group
- [ ] Update ECS service to use ALB

### HTTPS
- [ ] Request ACM certificate (DNS validation)
- [ ] Add CNAME validation record at registrar
- [ ] Wait for certificate issuance
- [ ] Add HTTPS listener to ALB
- [ ] Add CNAME record at registrar pointing domain to ALB DNS
- [ ] Test HTTPS endpoint

### S3 — file attachments
- [ ] Create S3 bucket in same region as ECS
  - [ ] Block all public access: ON
  - [ ] Encryption: SSE-S3 (default)
  - [ ] Versioning: off (enable for production if needed)
- [ ] Add CORS policy (required for browser uploads)
- [ ] Create lifecycle rule (expire attachments after 365 days, clean multipart after 7 days)
- [ ] Create IAM policy `TaskManagerS3AttachmentsPolicy` scoped to `attachments/*`
- [ ] Local dev: attach policy to IAM user, add keys to `.env`
- [ ] Production: attach policy to `ECSTaskRole` (no keys needed)
- [ ] Add `AWS_S3_BUCKET` and `AWS_REGION` to Secrets Manager
- [ ] Do NOT add `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` to Secrets Manager for production

### SQS — task assignment notifications
- [ ] Create DLQ first: `taskmanager-notifications-dlq.fifo` (FIFO, no redrive policy)
- [ ] Create main queue: `taskmanager-notifications.fifo`
  - [ ] Type: FIFO
  - [ ] Visibility timeout: 30 seconds
  - [ ] Content-based deduplication: OFF (we provide explicit MessageDeduplicationId)
  - [ ] Dead-letter queue: point to DLQ above, MaxReceiveCount: 3
- [ ] Note the queue URL (shown in SQS console queue details)
- [ ] Create IAM policy with `sqs:SendMessage` (API task role) + `sqs:ReceiveMessage`, `sqs:DeleteMessage`, `sqs:GetQueueAttributes` (worker task role)
- [ ] Attach SQS policy to `ECSTaskRole`
- [ ] Add `SQS_QUEUE_URL` and `SQS_REGION` to Secrets Manager (or ECS task definition env vars)
- [ ] Create worker ECS task definition
  - [ ] Same image URI as API
  - [ ] Command override: `python,-m,worker.main`
  - [ ] Same env vars from Secrets Manager
  - [ ] ECSTaskRole with SQS + SES permissions attached
- [ ] Create worker ECS service (Fargate, 1 task, no ALB needed)
- [ ] Verify worker logs show "Worker started — polling queue: ..."

### SES — email notifications
- [ ] Verify domain identity in SES console (eu-west-1)
  - [ ] Add 3 DKIM CNAME records at domain registrar
  - [ ] Wait for "Verified" status (minutes to hours for DNS propagation)
- [ ] Verify sender email address (or use domain — any @domain.com address works after domain verified)
- [ ] In sandbox mode: verify recipient test email address
- [ ] Request production access when ready to send to real users
  - [ ] Mail type: Transactional
  - [ ] Describe use case clearly (task assignment notifications)
- [ ] Create IAM policy: `ses:SendEmail` + `ses:SendRawEmail` on Resource `*`
- [ ] Attach SES policy to `ECSTaskRole` (worker task role)
- [ ] Add `SES_REGION` and `SES_FROM_EMAIL` to Secrets Manager / task definition env vars
- [ ] Test: assign a task to a verified email address, confirm email arrives in inbox

### ElastiCache — Redis (token store + cache)
- [ ] Create ElastiCache subnet group using private subnets only
- [ ] Create `taskmanager-redis-sg` security group
  - [ ] Inbound: TCP 6379 from ECS task security group (NOT the ALB SG, NOT 0.0.0.0/0)
- [ ] Create ElastiCache Serverless cache
  - [ ] Attach `taskmanager-redis-sg` (remove the default security group)
  - [ ] Use the subnet group created above
- [ ] Note the endpoint: `*.serverless.*.cache.amazonaws.com:6379`
- [ ] Add `REDIS_URL=rediss://{endpoint}/0` to Secrets Manager (full URL with `rediss://` scheme)
- [ ] Add `REDIS_URL` ValueFrom entry to both API and worker ECS task definitions
- [ ] Force-deploy both ECS services
- [ ] Verify: login returns tokens, logout invalidates refresh token, re-use of old token returns 401

### CloudWatch — monitoring and logging
- [ ] Attach CloudWatch IAM policy to ECS task role:
  - [ ] `cloudwatch:PutMetricData` (Resource: `*`)
  - [ ] `logs:CreateLogGroup`, `logs:CreateLogStream`, `logs:PutLogEvents`, `logs:DescribeLogStreams` (Resource: `arn:aws:logs:*:*:log-group:/taskmanager/*`)
- [ ] Add to ECS task definition environment (not secrets — no credentials here):
  - [ ] `CLOUDWATCH_ENABLED=true`
  - [ ] `CLOUDWATCH_REGION=eu-west-1`
  - [ ] `CLOUDWATCH_NAMESPACE=TaskManager`
  - [ ] `CLOUDWATCH_LOG_GROUP=/taskmanager/app`
  - [ ] `CLOUDWATCH_LOG_STREAM=api`
- [ ] Force-deploy ECS service, verify startup log: "CloudWatch log handler attached → /taskmanager/app/..."
- [ ] Verify log group `/taskmanager/app` appears in CloudWatch console (eu-west-1)
- [ ] Hit a few endpoints, verify metrics appear under Custom namespaces → TaskManager
- [ ] Create CloudWatch Alarms:
  - [ ] `ErrorCount > 10` over 5 minutes → SNS notification
  - [ ] `RequestLatency p95 > 2000ms` over 5 minutes → SNS notification
  - [ ] `RequestCount < 1` over 5 minutes (treat missing data as breaching) → SNS notification

### Security hardening
- [ ] Update ECS security group: only allow from ALB security group (not 0.0.0.0/0)
- [ ] Verify RDS has no public access
- [ ] Verify no hardcoded secrets in task definition
- [ ] Verify S3 bucket has block public access enabled
- [ ] Verify S3 IAM policy scoped to `attachments/*` prefix only

---

## Common Problems and Solutions

### Container fails to start — DNS resolution error

```
socket.gaierror: [Errno -2] Name or service not known
```

**Cause:** The hostname in DATABASE_URL can't be resolved. Either:
1. Wrong hostname (typo in RDS endpoint)
2. Container is in wrong VPC or subnet

**Fix:** Verify DATABASE_URL in task definition exactly matches the RDS endpoint. Verify both ECS and RDS are in the same VPC.

---

### Container fails to start — database does not exist

```
asyncpg.exceptions.InvalidCatalogNameError: database "taskmanager" does not exist
```

**Cause:** RDS instance was created without specifying an initial database name.

**Fix:** Connect to RDS and create the database manually, or add code to create it on startup (see `ensure_database_exists()` in `main.py`).

---

### Container fails to start — table does not exist

```
asyncpg.exceptions.UndefinedTableError: relation "users" does not exist
```

**Cause:** Migrations haven't run. Database exists but schema hasn't been created.

**Fix:** Ensure `alembic upgrade head` runs before the application starts serving requests.

---

### ECS deployment circuit breaker triggered

```
ECS Deployment Circuit Breaker was triggered
```

**Cause:** The new task definition failed to start successfully multiple times.

**Fix:** Check CloudWatch Logs for the stopped tasks. The actual error is in the logs. Common causes: wrong image, bad environment variables, application crash on startup.

---

### ECR push shows "Already exists" — same digest

**Cause:** Docker's content-addressable storage — if file contents haven't changed, the layer hash is identical. Docker correctly identifies it as the same data.

**Fix:** Verify your source files actually changed. If they did, try `docker build --no-cache`. If still same digest, the built image may already be correct and the issue is elsewhere (e.g., ECS not pulling new image because it's using a cached version).

---

### ALB target shows "unhealthy"

**Cause:** ALB health checks are failing. Could be:
1. Container not starting (check ECS logs)
2. Wrong port in target group
3. Health check path returns non-200
4. Security group blocking ALB → ECS traffic

**Fix:** Check in order — ECS task is running → container logs show app started → security group allows ALB SG on port 8000 → health check path is correct.

---

### Secrets Manager injection fails

```
ResourceNotFoundException: Secrets Manager can't find the specified secret
```

**Cause:** Either the secret ARN is wrong, or the execution role doesn't have `secretsmanager:GetSecretValue` permission.

**Fix:** Verify the ARN includes the 6-character suffix AWS adds. Verify `ecsTaskExecutionRole` has the inline policy allowing `GetSecretValue` on that ARN.

---

### S3 presigned URL — SignatureDoesNotMatch

```
<Error><Code>SignatureDoesNotMatch</Code>
```

**Cause:** One of three things:
1. boto3 client not configured with `signature_version="s3v4"` — defaults to legacy SigV2 which most regions reject
2. boto3 client using the global endpoint (`s3.amazonaws.com`) instead of the regional one — global endpoint redirects, breaking the signature
3. Secret key in `.env` is wrong (copied incorrectly, special characters corrupted)

**Fix:**
```python
boto3.client(
    "s3",
    region_name=settings.AWS_REGION,
    endpoint_url=f"https://s3.{settings.AWS_REGION}.amazonaws.com",  # regional endpoint
    config=Config(signature_version="s3v4"),                          # force SigV4
)
```

If the signature still fails, verify credentials work with a direct API call (not presigned URL). If `delete_object` returns `AccessDenied` (not `SignatureDoesNotMatch`), the credentials are valid and the issue is presigned URL specific.

---

### S3 presigned URL — HTTP 302 redirect then failure

```
urllib.error.HTTPError: HTTP Error 302: Moved Temporarily
```

**Cause:** boto3 generated the presigned URL using the global S3 endpoint (`s3.amazonaws.com`) instead of the regional endpoint. S3 redirects to the correct region, but the presigned URL signature is tied to the original host — after the redirect, the host changes and the signature no longer matches.

**Fix:** Set `endpoint_url=f"https://s3.{region}.amazonaws.com"` in the boto3 client. Also, avoid using `requests` to follow S3 redirects — use `urllib.request` which raises on redirect instead of silently following it with a broken signature.

---

### S3 presigned URL — requests library breaks signature

**Cause:** The `requests` library parses and re-serializes URLs before sending. This can alter URL encoding of query parameters (e.g. decoding `%2B` to `+` or vice versa), which changes the string S3 uses to verify the signature.

**Fix:** Use `urllib.request` for S3 presigned URL uploads. `urllib.request` sends the URL byte-for-byte as generated by boto3:

```python
import urllib.request
req = urllib.request.Request(presigned_url, data=file_bytes, method="PUT")
with urllib.request.urlopen(req) as resp:
    print(resp.status)  # 200
```

---

### S3 upload — AuthorizationQueryParametersError wrong region

```
<Code>AuthorizationQueryParametersError</Code>
<Message>the region 'eu-west-1' is wrong; expecting 'eu-north-1'</Message>
```

**Cause:** The boto3 client was created with the wrong `region_name`. The presigned URL embeds the region in the credential scope — if this doesn't match the bucket's actual region, S3 rejects it.

**Fix:** Check the bucket's region in S3 console and update `AWS_REGION` in `.env` to match.

---

### S3 — AccessDenied on object operations

```
botocore.errorfactory.AccessDenied: not authorized to perform: s3:PutObject
```

**Cause:** The IAM user or role doesn't have the required permission on the specific resource.

**Fix:** Check the IAM policy attached to the user/role. Common mistakes:
- Policy resource is `arn:aws:s3:::bucket/*` but the key doesn't start with the expected prefix
- `s3:ListBucket` is missing (required for listing, needs the bucket ARN not `bucket/*`)
- Policy is attached to the wrong entity (user vs role)

For local dev (IAM user), verify with:
```bash
aws s3 cp test.txt s3://your-bucket/attachments/test.txt
```
If this works, the credentials and policy are fine.

---

### SQS — QueueDoesNotExist

**Cause:** The `SQS_QUEUE_URL` is wrong, or the queue was created in a different region than `SQS_REGION`. FIFO queues must have names ending in `.fifo`.

**Fix:** Copy the queue URL from SQS console → queue details page. Verify `SQS_REGION` matches the region shown in the URL (`sqs.eu-west-1.amazonaws.com`).

---

### SQS — AccessDenied

```
botocore.exceptions.ClientError: An error occurred (AccessDenied) when calling the SendMessage operation
```

**Cause:** The IAM role doesn't have the required SQS permission, or the policy ARN specifies the wrong region.

**Fix:** Check the ECS task role → attached policies. Verify the SQS queue ARN in the policy uses the correct region (`eu-west-1`, not `eu-north-1`). The full ARN format is: `arn:aws:sqs:REGION:ACCOUNT_ID:queue-name.fifo`.

---

### SQS — wrong region (AWS_REGION vs SQS_REGION)

**Cause:** Using `AWS_REGION` (which may be `eu-north-1`) for SQS when the queue is in `eu-west-1`. boto3 calls the wrong regional SQS endpoint and gets `QueueDoesNotExist`.

**Fix:** Add a dedicated `SQS_REGION` env var and use it when constructing the SQS client. Never reuse the primary AWS region variable for services in different regions.

---

### SQS — messages not being deleted, piling up

**Cause:** `delete_message` is failing silently, or the worker is crashing before reaching the delete call. The `ReceiptHandle` also expires after `VisibilityTimeout` seconds — if processing takes longer than that, the handle is invalid by the time you try to delete.

**Fix:** Increase `VisibilityTimeout` in `receive_message` to be longer than the maximum processing time. Check worker logs for `Failed to process message` errors.

---

### SES — MessageRejected: Email address is not verified

```
botocore.exceptions.ClientError: MessageRejected: Email address is not verified
```

**Cause:** SES account is in sandbox mode and the recipient's email is not a verified identity.

**Fix:** Either verify the recipient address in SES console (for testing), or request production access to remove sandbox restrictions.

---

### SES — email delivered but goes to spam

**Cause:** DKIM records not set up correctly, or not fully propagated yet.

**Fix:** SES console → Verified identities → your domain → DKIM status. If "Pending", wait for DNS propagation. If "Failed", re-copy the CNAME records from SES console exactly (they're case-sensitive). Use `dig CNAME xxxxxxxxxxxxx._domainkey.yourdomain.com` to verify the record is visible.

---

### SES — NoCredentialsError in production

```
botocore.exceptions.NoCredentialsError: Unable to locate credentials
```

**Cause:** The worker ECS task definition doesn't have a task role attached, or the task role doesn't have SES permissions.

**Fix:** ECS console → task definition → task role (not execution role). Must have `ses:SendEmail` + `ses:SendRawEmail`. After fixing, create a new task definition revision and force-deploy the worker service.

---

### Worker ECS service starts but processes no messages

**Cause:** Worker is running but connecting to the wrong queue, or has no SQS permissions.

**Fix:** Check worker CloudWatch logs for "Worker started — polling queue: ..." — the URL logged should match your queue URL. If you see `AccessDenied` or `QueueDoesNotExist`, the env vars or IAM role are wrong.

---

### ElastiCache — ValueError: Redis URL must specify one of the following schemes

```
ValueError: Redis URL must specify one of the following schemes (redis://, rediss://, unix://)
```

**Cause:** `REDIS_URL` in the ECS task is empty, missing the scheme, or set to just the hostname. If the variable is missing from the task definition entirely, the app falls back to the config default `redis://redis:6379/0` which can't resolve in ECS — but an empty string or bare hostname causes this ValueError immediately.

**Fix:** Verify the ECS task definition has `REDIS_URL` in its secrets list (ValueFrom → Secrets Manager). Check Secrets Manager to confirm the value starts with `rediss://` (two s's) and ends with `/0`.

---

### ElastiCache — 504 on login after adding Redis

**Cause:** ECS cannot reach the ElastiCache endpoint. The login endpoint tries to store the JTI in Redis; if the connection hangs, the request times out and the ALB returns 504.

**Fix:** Check in this order:
1. ElastiCache Console → your cache → **Security groups** — is `taskmanager-redis-sg` attached? Not the default SG.
2. `taskmanager-redis-sg` inbound rules — source must be the ECS task security group (`sg-xxx`), port 6379.
3. ECS service → running task → Network — confirm the task uses the same security group that's in the Redis SG source.
4. VPC IDs match between ElastiCache and ECS.

---

### ElastiCache — EVAL / Lua scripts not supported

```
redis.exceptions.ResponseError: ERR unknown command 'EVAL'
```

**Cause:** ElastiCache Serverless (cluster-backed) does not support `EVAL`. Any Lua scripting must be replaced with sequential Redis commands.

**Fix:** Replace `client.eval(script, ...)` with separate `await client.get(...)`, `await client.delete(...)`, `await client.setex(...)` calls. Accept the small non-atomic window — for token rotation this is acceptable.

---

### ElastiCache — KEYS command returns nothing or errors

**Cause:** `KEYS` is not supported in cluster mode (which ElastiCache Serverless uses internally). It either returns empty or raises an error.

**Fix:** Use `SCAN` with a cursor loop instead:
```python
cursor, keys = await client.scan(cursor, match=pattern, count=100)
```
Loop until `cursor == 0` to collect all matching keys across all slots.

---

### ElastiCache — CROSSSLOT error in pipeline

```
redis.exceptions.ResponseError: CROSSSLOT Keys in request don't hash to the same slot
```

**Cause:** A `MULTI/EXEC` pipeline (the default when using `client.pipeline()`) was used with two keys that hash to different cluster slots. Transactions in Redis Cluster must have all keys in the same slot.

**Fix:** Use two separate `await` calls instead of a pipeline, or use hash tags in your key names to force them to the same slot: `{refresh_jti}:old` and `{refresh_jti}:new` — the `{refresh_jti}` tag makes Redis hash both keys to the same slot.

---

### RDS not reachable from local machine

**Cause:** RDS is in a private subnet with no public access.

**Fix options:**
1. Temporarily enable public access on RDS + whitelist your IP in RDS security group
2. Use SSM Session Manager port forwarding through an EC2 instance
3. Use a Bastion Host

---

## CI/CD — GitHub Actions {#cicd}

This project uses GitHub Actions for continuous integration and continuous deployment. Two workflows are defined in `.github/workflows/`:

- **`ci.yml`** — runs on every pull request to `main`: lints the code with ruff and runs the full test suite against a real PostgreSQL database
- **`cd.yml`** — runs on every push to `main` (i.e. when a PR is merged): builds a new Docker image, pushes it to ECR, runs database migrations as a one-off ECS task, then deploys both ECS services

### Why separate CI and CD

CI runs on pull requests. Its job is to catch bugs before they reach `main`. CD runs after merge, when the code is already known to be clean. This means:

- Failed tests block the merge — they never reach production
- The deployment pipeline only fires on code that passed CI
- You get a clear audit trail: each GitHub Actions run shows exactly which commit triggered a deploy and what image was built

The two workflows trigger independently. CI triggers on `pull_request`, CD triggers on `push` to `main`. A merge to `main` produces a push event, which fires CD.

---

### OIDC Authentication — No Long-Lived Keys

The most important security decision in this pipeline is that **no AWS access keys are stored anywhere in GitHub**. Instead, the CD workflow uses OpenID Connect (OIDC) to authenticate with AWS.

#### How it works

```
GitHub Actions job starts
        │
        ▼
GitHub generates a short-lived JWT (JSON Web Token)
The token contains: repo name, branch, workflow name, commit SHA
        │
        ▼
Workflow calls AWS STS: AssumeRoleWithWebIdentity
Passes the JWT as proof of identity
        │
        ▼
AWS checks two things:
  1. Do I trust GitHub's OIDC provider?  → yes (you added it to IAM)
  2. Does the token match the trust condition?  → repo + branch match
        │
        ▼
AWS issues temporary credentials
(access key + secret + session token, valid ~1 hour)
        │
        ▼
Remaining workflow steps use these credentials automatically
Credentials expire when the job ends
```

No human ever sees these credentials. They are generated per-job and expire automatically. If someone steals a log file or environment dump from the runner, the credentials are already dead.

#### Setting up OIDC (one-time)

**Step 1 — Add GitHub as an OIDC identity provider in IAM:**

IAM Console → Identity providers → Add provider
- Provider type: OpenID Connect
- Provider URL: `https://token.actions.githubusercontent.com`
- Audience: `sts.amazonaws.com`

This tells AWS: "I trust identity tokens issued by GitHub Actions."

**Step 2 — Create an IAM role with a trust policy:**

IAM → Roles → Create role → Web identity

Trust policy (what GitHub Actions is allowed to assume this role):
```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Federated": "arn:aws:iam::YOUR_ACCOUNT_ID:oidc-provider/token.actions.githubusercontent.com"
      },
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": {
          "token.actions.githubusercontent.com:aud": "sts.amazonaws.com"
        },
        "StringLike": {
          "token.actions.githubusercontent.com:sub": "repo:YOUR_GITHUB_USERNAME/YOUR_REPO:ref:refs/heads/main"
        }
      }
    }
  ]
}
```

The `sub` condition is critical. It restricts which GitHub repository and branch can assume this role. Even if another repository on GitHub tried to assume it, AWS would reject it because the `sub` claim would not match.

**Step 3 — Attach permissions to the role:**

The deployment role needs exactly two AWS managed policies:

| Policy | Why it is needed |
|---|---|
| `AmazonEC2ContainerRegistryPowerUser` | Push Docker images to ECR |
| `AmazonECS_FullAccess` | Describe/register task definitions, run migration tasks, update services |

`AmazonECS_FullAccess` also includes `iam:PassRole` scoped to ECS, which is required when calling `run-task` — ECS needs permission to pass the task execution role and task role to the container.

**Step 4 — Add the role ARN to GitHub:**

GitHub repo → Settings → Variables → Actions → New repository variable:

| Variable | Value |
|---|---|
| `AWS_DEPLOY_ROLE_ARN` | `arn:aws:iam::123456789012:role/github-deploy` |

This is stored as a variable (not a secret) because it contains no credentials — it is just an identifier.

---

### CI Workflow — `ci.yml`

```
Trigger: pull_request to main
         push to main
```

**Lint job:**
1. Check out code
2. Install ruff
3. Run `ruff check .` — fails immediately if any linting errors exist

**Test job:**
1. Spin up a PostgreSQL 16 service container (health-checked before tests run)
2. Check out code
3. Install all dependencies from `requirements-dev.txt`
4. Run `pytest -v --tb=short`

The test job sets these environment variables:

```yaml
DATABASE_URL: postgresql+asyncpg://postgres:postgres@localhost:5432/taskmanager_test
SECRET_KEY: ci-test-secret-key-not-used-in-production
CLOUDWATCH_ENABLED: "false"
REDIS_URL: redis://localhost:6379/0  # not used — fakeredis replaces it
```

`CLOUDWATCH_ENABLED: "false"` prevents the app from trying to connect to real CloudWatch during tests. Redis is replaced entirely by `fakeredis` in the test fixtures — no real Redis service is needed.

#### Test infrastructure

Tests use a separate PostgreSQL database (`taskmanager_test`) that is created fresh for each CI run by the service container. The test fixtures:

- Create all tables once at session start (`setup_database`)
- Provide a real async database session per test (`db`)
- Clear all rows after each test (table truncation, not drop/recreate — faster)
- Replace `get_db` dependency with the test session via FastAPI `dependency_overrides`
- Replace Redis with `fakeredis.aioredis.FakeRedis` via `unittest.mock.patch`

All tests are async, using `pytest-asyncio` with `asyncio_mode = "auto"` and `asyncio_default_test_loop_scope = "session"` so all fixtures and tests share the same event loop — required to avoid cross-loop conflicts with asyncpg connections.

---

### CD Workflow — `cd.yml`

```
Trigger: push to main
```

The full deployment pipeline runs in a single job with these stages:

#### Stage 1 — AWS authentication

```yaml
- uses: aws-actions/configure-aws-credentials@v4
  with:
    role-to-assume: ${{ vars.AWS_DEPLOY_ROLE_ARN }}
    aws-region: eu-west-1
```

This performs the OIDC exchange described above. All subsequent steps in the job automatically use the temporary credentials returned by AWS STS.

#### Stage 2 — Build and push Docker image

```yaml
IMAGE=$REGISTRY/$ECR_REPOSITORY:$IMAGE_TAG
docker build -t $IMAGE .
docker push $IMAGE
docker tag $IMAGE $REGISTRY/$ECR_REPOSITORY:latest
docker push $REGISTRY/$ECR_REPOSITORY:latest
```

The image is tagged with the full git commit SHA (`github.sha`). This makes every image uniquely traceable to the exact commit that produced it. The `latest` tag is also pushed for convenience but is never used in task definitions — always reference the SHA tag in production to ensure you know exactly what is running.

#### Stage 3 — Update task definition

```yaml
aws ecs describe-task-definition --task-definition taskmanager \
  --query taskDefinition > task-definition.json
```

This fetches the current live task definition. The `amazon-ecs-render-task-definition` action then swaps only the image URI inside it, leaving all other settings (CPU, memory, environment variables, roles, log configuration) unchanged.

Read-only fields that ECS rejects on re-registration are stripped with `jq`:
```bash
jq 'del(.taskDefinitionArn, .revision, .status, .requiresAttributes,
        .compatibilities, .registeredAt, .registeredBy)'
```

The cleaned definition is registered as a new revision. ECS task definitions are immutable and versioned — each deployment produces a new revision number (e.g. `taskmanager:42`).

#### Stage 4 — Run database migrations

This is the most important architectural decision in the pipeline. Migrations run **before** the new application code is deployed to the running services.

```bash
aws ecs run-task \
  --cluster taskmanager \
  --task-definition taskmanager:42 \
  --launch-type FARGATE \
  --network-configuration "awsvpcConfiguration={...}" \
  --overrides '{
    "containerOverrides": [{
      "name": "api",
      "command": ["alembic", "upgrade", "head"]
    }]
  }'
```

This starts a **one-off ECS task** using the new image revision but overrides the command to `alembic upgrade head` instead of the normal application startup command. The task:

1. Pulls the new image from ECR
2. Connects to the production RDS database
3. Runs all pending migrations
4. Exits with code 0 on success, non-zero on failure

The workflow waits for the task to stop (`aws ecs wait tasks-stopped`) then reads the container exit code. If it is non-zero, the pipeline fails here and the running services are **never touched** — users continue on the old version with no disruption.

**Why run migrations as a separate ECS task and not inside the app startup:**

Running `alembic upgrade head` inside the application's lifespan function is an anti-pattern for several reasons:

- If you have 3 running tasks and they all restart simultaneously, all 3 try to run migrations at the same time — migrations are not safe to run concurrently
- If a migration fails, the app crashes on startup and ECS marks the deployment as failed, but by then some tasks may have partially applied migrations
- There is no way to abort the deployment before touching production if migrations fail — the new code is already being deployed

The one-off task pattern solves all of this: migrations run exactly once, in a controlled environment, before any traffic-serving container is changed.

#### Stage 5 — Deploy services

```yaml
- uses: aws-actions/amazon-ecs-deploy-task-definition@v2
  with:
    task-definition: task-definition.json
    service: taskmanager-api
    cluster: taskmanager
    wait-for-service-stability: true
```

This registers the updated task definition and triggers a rolling deployment on the ECS service. ECS replaces old tasks with new ones according to the deployment configuration (minimum healthy percent, maximum percent).

`wait-for-service-stability: true` makes the workflow block until ECS confirms the service is stable — all new tasks are running and healthy. If tasks crash on startup (e.g. app bug, missing environment variable), this step times out and the workflow fails, making the problem visible immediately in the GitHub Actions UI.

The worker service is deployed after the API service. This ensures the API is serving the new version before the worker switches over.

---

### Deployment configuration — zero downtime with one task

By default, with a desired count of 1, ECS will stop the old task before starting the new one, creating a brief gap where no task is running. To avoid this:

ECS Console → your service → Update service → Deployment configuration:
- **Minimum healthy percent**: `100` — ECS must keep 100% of desired tasks running at all times
- **Maximum percent**: `200` — ECS is allowed to run up to 200% (i.e. 2 tasks) during deployment

With these settings, ECS starts the new task first, waits for it to pass health checks, then stops the old task. On Fargate this costs nothing extra — you only pay for the ~60 seconds both tasks overlap.

---

### GitHub repository variables vs secrets

Two types of stored values are used in this pipeline:

**Variables** (`vars.NAME`) — for non-sensitive identifiers that are useful to see in logs:
- `AWS_DEPLOY_ROLE_ARN` — the IAM role ARN (contains no credentials)
- `ECS_SUBNET_ID` — subnet identifier
- `ECS_SECURITY_GROUP_ID` — security group identifier

**Secrets** (`secrets.NAME`) — for sensitive values that should never appear in logs. This project does not store any AWS credentials in GitHub secrets because OIDC eliminates the need. Application secrets (database passwords, JWT keys, etc.) are stored in AWS Secrets Manager and injected into ECS tasks at runtime — they never pass through GitHub at all.

---

### What to check after a deployment

1. **GitHub Actions tab** — both CI and CD jobs green
2. **ECR** — new image tag (commit SHA) visible with a recent push timestamp
3. **ECS → cluster → Tasks → Stopped** — find the migration task, confirm exit code `0`
4. **ECS → service → Events** — "service has reached a steady state" with a recent timestamp
5. **Application** — hit the `/docs` or `/api/v1/health` endpoint and confirm a response

---

*This guide documents the deployment of the TaskManager FastAPI application to AWS ECS Fargate with RDS PostgreSQL and S3 file attachments. Last updated 2026-04-18.*
---

## Lambda — Serverless Worker <a name="lambda"></a>

### What is Lambda

AWS Lambda is a **serverless compute service** — you upload code (or a Docker image), define what triggers it, and AWS runs it without you managing any servers, OS, or runtime environment.

Key characteristics:

- **Event-driven** — Lambda does not run continuously. It executes in response to a trigger (SQS message, HTTP request via API Gateway, S3 upload, scheduled cron, etc.) and stops when the handler returns.
- **Stateless** — each invocation is independent. No data persists in memory between invocations. Persistent state must live in external services (S3, RDS, DynamoDB, etc.).
- **Pay per use** — you are billed only for the milliseconds your code actually runs, not for idle time. The free tier covers 1 million invocations and 400,000 GB-seconds of compute per month.
- **Auto-scaling** — Lambda scales horizontally by default. If 100 messages arrive simultaneously, AWS runs 100 concurrent Lambda instances. No configuration needed.

#### Execution model

When a trigger fires:
1. AWS finds (or starts) a container running your function
2. Your `handler()` function is called with the event payload
3. Your code runs, returns a response, and the container is either reused for the next invocation or discarded

#### Cold starts

If no container is available when an invocation arrives, AWS must start a new one. This is called a **cold start** and adds latency (~200ms–2s depending on runtime and image size). Subsequent invocations reuse the warm container and start in milliseconds.

Cold starts happen when:
- The function has not been invoked recently (~15 min idle)
- Concurrent invocations exceed the number of warm containers

For a background worker processing emails, cold start latency is irrelevant — a few hundred milliseconds added to email delivery does not matter.

#### Constraints

| Limit | Value |
|---|---|
| Max execution time | 15 minutes per invocation |
| Memory | 128 MB – 10 GB |
| Deployment package (zip) | 250 MB unzipped |
| Deployment package (container image) | 10 GB |
| Concurrent executions (default) | 1,000 per region (can be increased) |

#### Deployment options

Lambda functions can be deployed as:
- **Zip package** — upload a `.zip` of your code and dependencies directly
- **Container image** — build a Docker image using AWS's Lambda base image, push to ECR, point Lambda at it. This is what this project uses — it reuses the existing Docker workflow and has a 10 GB size limit vs 250 MB for zips.

---

### Why Lambda for the worker

The original architecture ran a separate ECS Fargate container that polled SQS in a `while True` loop 24/7. This worked but was wasteful — the container spent most of its time idle, waiting for messages that arrive infrequently.

Lambda replaces it with an event-driven model:
- SQS triggers Lambda automatically when messages arrive — no polling loop needed
- Lambda runs only when there is work to do — idle time costs nothing
- AWS free tier covers 1 million Lambda invocations per month
- Scales automatically — if 50 messages arrive simultaneously, AWS runs 50 Lambda instances in parallel

### Architecture

```
FastAPI API (ECS)
      │
      │  publish_task_assigned() → ~5ms, non-blocking
      ▼
SQS FIFO Queue (taskmanager-notifications.fifo)
      │
      │  AWS triggers Lambda automatically
      ▼
Lambda (taskmanager-sqs-worker)
      │
      │  send_task_assigned_email()
      ▼
SES → recipient inbox
```

### Project structure

```
docker_aws/
└── lambda/
    ├── handler.py        ← Lambda entrypoint (replaces worker/main.py)
    ├── Dockerfile        ← Lambda-compatible image
    └── requirements.txt  ← minimal deps: boto3, pydantic-settings only
```

### How the handler works

```python
def handler(event: dict, context) -> dict:
    failed = []
    for record in event.get("Records", []):
        message_id = record["messageId"]
        try:
            body = json.loads(record["body"])
            _handle_message(body)
        except Exception as exc:
            failed.append({"itemIdentifier": message_id})
    return {"batchItemFailures": failed}
```

- Lambda receives up to 10 SQS messages per invocation (configured on the trigger)
- `batchItemFailures` — if one message fails, only that message is retried; successfully processed messages are not re-delivered. Without this, a single failure would retry the entire batch.
- SQS automatically deletes messages that were not returned in `batchItemFailures`

### IAM role

The Lambda execution role (`taskmanager-lambda-worker-role`) has two policies:
- `AWSLambdaSQSQueueExecutionRole` — allows Lambda to read from and delete messages in SQS, and write logs to CloudWatch
- `AmazonSESFullAccess` — allows sending emails via SES

**Important:** do not pass `aws_access_key_id` and `aws_secret_access_key` explicitly to boto3 clients used in Lambda. Lambda injects temporary credentials (access key + secret + **session token**) as environment variables. If you pass only the access key and secret explicitly, the session token is missing and all AWS API calls fail with `InvalidClientTokenId`. Let boto3 use its credential chain automatically — it handles the session token correctly.

### Docker image

Lambda requires a single-platform `linux/amd64` image. Building with the default Docker buildx creates a multi-platform manifest list that Lambda rejects with:

```
The image manifest, config or layer media type for the source image is not supported.
```

Always build with:
```bash
docker build --platform linux/amd64 --provenance=false -f lambda/Dockerfile -t <image> .
```

`--provenance=false` prevents Docker from adding an attestation manifest, which also causes the multi-manifest issue.

The Dockerfile uses `public.ecr.aws/lambda/python:3.12` as the base image (AWS's official Lambda runtime) and only copies the modules the worker needs — `app/core/config.py` and `app/services/ses.py` — keeping the image small.

The build context must be the project root (not the `lambda/` directory) because the Dockerfile copies files from `app/`:
```bash
# from docker_aws/ root:
docker build -f lambda/Dockerfile .
```

### SQS trigger configuration

| Setting | Value | Why |
|---|---|---|
| Batch size | 10 | Process up to 10 messages per invocation |
| Report batch item failures | Enabled | Retry only failed messages, not the whole batch |
| Queue | taskmanager-notifications.fifo | FIFO ensures ordered delivery per MessageGroupId |

### Retry and DLQ behaviour

SQS + Lambda retries follow the same pattern as the old worker:

1. Lambda receives a message and starts processing
2. If `_handle_message()` raises an exception, the message ID is returned in `batchItemFailures`
3. SQS makes the message visible again after the visibility timeout (30s)
4. SQS retries delivery up to `maxReceiveCount` times (configured on the queue)
5. After `maxReceiveCount` failures, SQS moves the message to the DLQ (`taskmanager-notifications-dlq.fifo`) for manual inspection

### ECR repository

A separate ECR repository holds the worker image:
- API: `325460142433.dkr.ecr.eu-west-1.amazonaws.com/taskmanager/api`
- Worker: `325460142433.dkr.ecr.eu-west-1.amazonaws.com/taskmanager/worker`

### Makefile targets

```bash
make lambda-build    # build the worker image (linux/amd64, no provenance)
make lambda-push     # login to ECR and push
make lambda-update   # update Lambda function code to latest image
make lambda-setup    # full first-time setup: ECR repo + build + push + role + create + trigger
```

### CI/CD integration

The CD pipeline (`cd.yml`) builds and deploys both the API and the Lambda worker on every push to `main`:

1. Build API image → push to `taskmanager/api` → deploy to ECS
2. Build worker image → push to `taskmanager/worker` → `aws lambda update-function-code` → wait for update

The `github-deploy` IAM role has `AWSLambda_FullAccess` in addition to its existing ECR and ECS policies.

### What to check after a deployment

1. **GitHub Actions** — CD job green, both build steps and the Lambda deploy step succeeded
2. **ECR** — new image tag (commit SHA) visible in `taskmanager/worker`
3. **Lambda → Monitor → CloudWatch logs** — send a test SQS message and confirm `Email sent — SES message ID: ...` appears in the log stream
4. **Inbox** — confirm the test email was received

### Sending a test message manually

```bash
aws sqs send-message \
  --queue-url "https://sqs.eu-west-1.amazonaws.com/325460142433/taskmanager-notifications.fifo" \
  --message-body '{
    "event": "task.assigned",
    "task_id": "test-001",
    "task_title": "Test",
    "project_name": "TestProject",
    "assignee_email": "you@example.com",
    "assignee_name": "Your Name",
    "assigner_name": "Admin"
  }' \
  --message-group-id "notifications" \
  --message-deduplication-id "test-$(date +%s)" \
  --region eu-west-1
```

---
