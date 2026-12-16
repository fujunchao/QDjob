# QDjob Secondary Development

<p align="right"><a href="README.md">简体中文</a> · <a href="README.en.md">English</a></p>

QDjob automates selected daily tasks for the Qidian Reader service. This branch adds a Linux Docker Compose deployment with a real execution service, a separate administration UI, a local CAPTCHA sidecar, execution reports, and an offline release process.

## Deployment guides

- [Real executor and production operations](docs/REAL_EXECUTION.md)
- [Real executor administration](docs/REAL_ADMIN.md)
- [Simulation and isolated exercises](EXECUTION.md)
- [Deployment and configuration](docker_config.md)
- [Troubleshooting](error_resolution.md)
- [Full Chinese project guide](README_zh.md)

A real deployment requires you to provide account configuration, cookies, and CAPTCHA vision-service settings. `config.json` and `cookies/*.json` are ignored by Git and must not be committed. The real executor contacts upstream services. Review the rollback and security guidance, and validate the deployment in your own isolated environment first.

## Docker images

The image workflow is [`.github/workflows/docker-images.yml`](.github/workflows/docker-images.yml). Release tags trigger image builds and publishing to the GitHub Container Registry (GHCR). See the [release guide](RELEASE.md) for image and tag details.

## License and disclaimer

This project is distributed under the [GPL-3.0 license](LICENSE) in this repository. It is intended for learning and research. Follow applicable laws, service terms, and upstream requirements. You are responsible for your deployment, account security, and data protection.
