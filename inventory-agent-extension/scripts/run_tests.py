"""Run tests and write a credential-free report. Local database creation is explicit opt-in."""
import argparse
import json
import os
from pathlib import Path
import sys
import unittest
import time
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--create-local-empty-database',action='store_true')
    args=parser.parse_args()
    server=None
    if args.create_local_empty_database:
        info=conninfo_to_dict(os.environ.get('TEST_DATABASE_URL',''))
        if info.get('host')!='127.0.0.1' or not info.get('dbname','').startswith('inventory_stage2_'):
            raise RuntimeError('Local creation requires an explicit loopback TEST_DATABASE_URL and a dedicated inventory_stage2_ database name')
        target=info.pop('dbname')
        try:
            admin=None
            for attempt in range(100):
                try:
                    admin=psycopg.connect(**info,dbname='postgres',autocommit=True,connect_timeout=1)
                    break
                except psycopg.OperationalError: time.sleep(0.2)
            if admin is None: raise RuntimeError('Local test server did not become ready')
            with admin:
                # CREATE DATABASE fails if this name already exists; no reused database is cleared.
                admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(target)))
                server=admin.execute('SELECT version()').fetchone()[0].split(' on ')[0]
        except Exception: raise RuntimeError('Could not create the explicitly configured empty local test database; details suppressed') from None
    suite=unittest.defaultTestLoader.discover(str(ROOT/'tests'))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    report={'python':sys.version.split()[0],'postgresql':server,'tests_run':result.testsRun,
        'passed':result.testsRun-len(result.failures)-len(result.errors)-len(result.skipped),
        'failures':len(result.failures),'errors':len(result.errors),
        'skipped':[{'test':t.id(),'reason':reason} for t,reason in result.skipped],
        'integration_database':'explicitly configured disposable loopback database' if args.create_local_empty_database else 'only TEST_DATABASE_URL if explicitly set',
        'credentials_logged':False}
    target='stage3-tests.json' if (ROOT/'notebooks/inventory_agent_stage3.ipynb').exists() else 'stage2-tests.json'
    (ROOT/'reports'/target).write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    return 0 if result.wasSuccessful() else 1

if __name__=='__main__': raise SystemExit(main())
