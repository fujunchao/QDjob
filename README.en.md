# QDjob Secondary Development

<p align="right"><a href="README.md">简体中文</a> · <a href="README.en.md">English</a></p>

QDjob automates selected daily tasks for the Qidian Reader service. This community-maintained branch focuses on Linux and Docker Compose, with a real execution service, a separate administration UI, a local CAPTCHA sidecar, reports, and isolated simulation tools.

This documentation covers the [`secondary-development` branch](https://github.com/fujunchao/QDjob/tree/secondary-development). Deploy using this branch's source, or matching images and Compose files from a secondary-development release tag.

## Deployment guides

- [Real executor and production operations](docs/REAL_EXECUTION.md)
- [Real executor administration](docs/REAL_ADMIN.md)
- [Simulation and isolated exercises](EXECUTION.md)
- [Deployment and configuration](docker_config.md)
- [Troubleshooting](error_resolution.md)
- [Chinese feature, deployment, and security guide](README_zh.md)

A real deployment requires you to provide account configuration, cookies, and CAPTCHA vision-service settings. `config.json` and `cookies/*.json` are ignored by Git and must not be committed. The real executor contacts upstream services. Review the rollback and security guidance, and validate the deployment in your own isolated environment first.

## Docker images

The image workflow is [`.github/workflows/docker-images.yml`](.github/workflows/docker-images.yml). Pushes to the secondary-development branch run tests and build checks. Release tags trigger image builds and publishing to the GitHub Container Registry (GHCR). Browse published versions on [GitHub Releases](https://github.com/fujunchao/QDjob/releases).

## Contributing and license

This project is released under [GPL-3.0](LICENSE). Contributions to code and documentation are welcome through pull requests. Remove cookies, API keys, account identifiers, and private network addresses before sharing reproduction material or log excerpts.

Follow applicable law, upstream service terms, and account authorization requirements, and protect runtime data. This project builds on upstream QDjob and retains the repository's license and source acknowledgements.
